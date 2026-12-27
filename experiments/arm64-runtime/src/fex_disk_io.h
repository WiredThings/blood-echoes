// SPDX-License-Identifier: MIT
#pragma once
#include "fex_disk_format.h"
#include "bb_stutter_audit.h"
#include <filesystem>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <cerrno>
#include <atomic>
#include <array>
#include <mutex>
#include <map>
#include <algorithm>
#include <utility>
#include <memory>
#include <optional>
#include <bit>
namespace BbFexDisk {
namespace fs=std::filesystem;
// A storage envelope only: the original directory and selected compiled-unit
// checks remain authoritative. No code identity, relocation or JIT policy is
// decided by this index. One immutable routing snapshot is retained per loader.
class ContainerIndex {
 static constexpr size_t HeaderBytes=88,PackBytes=40,RouteBytes=16;
 static constexpr uint64_t OffsetMask=(uint64_t{1}<<56)-1;
 struct Pack {std::string name;uint64_t bytes{};};
 std::vector<std::byte> raw;std::array<Pack,32> packs;
 size_t count{},pack_count{};
 static uint64_t Word(std::span<const std::byte> data,size_t at){uint64_t n=0;for(unsigned i=0;i<8;++i)n|=uint64_t(std::to_integer<unsigned>(data[at+i]))<<(8*i);return n;}
 uint64_t Route(size_t shard,bool catalog)const{return Word(raw,HeaderBytes+pack_count*PackBytes+shard*RouteBytes+size_t(catalog)*8);}
public:
 static constexpr size_t MaxBytes=HeaderBytes+32*PackBytes+MaxShards*RouteBytes+32;
 static constexpr size_t MaxSegmentBytes=1u<<30;
 struct Range {const std::string& name;size_t offset,bytes,physical_bytes,slot;};
 ContainerIndex(std::vector<std::byte> data,const Directory& directory,const Digest& directory_digest):raw(std::move(data)){
  Require(raw.size()>=HeaderBytes+32&&raw.size()<=MaxBytes,"FEX container index size");
  Require(!memcmp(raw.data(),"BFXPACK1",8)&&!memcmp(raw.data()+8,directory.key.data(),32)&&!memcmp(raw.data()+40,directory_digest.data(),32),"FEX container index identity");
  count=Word(raw,72);pack_count=Word(raw,80);
  Require(count==directory.shards.size()&&count<=MaxShards&&pack_count&&pack_count<=packs.size()&&raw.size()==HeaderBytes+pack_count*PackBytes+count*RouteBytes+32,"FEX container index shape");
  const auto hash=BbCpuCache::Hash(std::span<const std::byte>{raw}.first(raw.size()-32));Require(!memcmp(hash.data(),raw.data()+raw.size()-32,32),"FEX container index checksum");
  for(size_t n=0;n<pack_count;++n){
   const auto at=HeaderBytes+n*PackBytes;auto& pack=packs[n];pack.name="container-";
   for(size_t i=0;i<32;++i){const auto b=std::to_integer<unsigned>(raw[at+i]);pack.name+="0123456789abcdef"[b>>4];pack.name+="0123456789abcdef"[b&15];}pack.name+=".bin";
   pack.bytes=Word(raw,at+32);Require(pack.bytes>=40&&pack.bytes<=MaxSegmentBytes,"FEX container byte budget");
   for(size_t i=0;i<n;++i)Require(packs[i].name!=pack.name,"FEX duplicate container");
  }
  for(size_t n=0;n<count;++n)for(bool catalog:{false,true}){
   const auto& shard=directory.shards[n];const auto bytes=catalog?shard.catalog_bytes:shard.file_bytes;
   if(Route(n,catalog))(void)Resolve(n,catalog,bytes);
  }
 }
 std::optional<Range> Resolve(size_t shard,bool catalog,size_t bytes)const{
  Require(shard<count,"FEX container shard range");const auto route=Route(shard,catalog);if(!route)return {};
  const auto slot=route>>56,offset=route&OffsetMask;
  Require(slot<pack_count&&offset>=40&&offset%16==0&&bytes&&offset<packs[slot].bytes&&bytes<=packs[slot].bytes-offset,"FEX container selected range");
  return Range{packs[slot].name,size_t(offset),bytes,size_t(packs[slot].bytes),size_t(slot)};
 }
 std::span<const std::byte> Identity()const{return std::span(raw).last(32);}
 bool Matches(std::span<const std::byte> digest)const{
  return digest.size()==32&&!memcmp(digest.data(),raw.data()+raw.size()-32,32);
 }
 Range PageRange(uint32_t page,size_t size)const{
  const size_t slot=page>>16,offset=size_t(page&65535)*size;
  Require(size==16384&&slot<pack_count&&offset<packs[slot].bytes,"FEX hint page bounds");
  const auto& pack=packs[slot];
  return {pack.name,offset,std::min(size,size_t(pack.bytes)-offset),size_t(pack.bytes),slot};
 }
 size_t Bytes()const{size_t bytes=sizeof(*this)+raw.capacity();for(const auto& p:packs)bytes+=p.name.capacity();return bytes;}
};
// A pinned, initially canonical private directory avoids repeated path walks.
// Each child is a generated single component and is opened without following
// links. No file-content or ownership trust is derived from a path alone.
struct FileStamp {
 struct stat value{};
 uint64_t offset{},physical_bytes{};
 bool operator==(const FileStamp& other)const{
  const auto& a=value;const auto& b=other.value;
  return offset==other.offset&&physical_bytes==other.physical_bytes&&a.st_dev==b.st_dev&&a.st_ino==b.st_ino&&a.st_size==b.st_size&&a.st_uid==b.st_uid&&a.st_mode==b.st_mode&&a.st_nlink==b.st_nlink&&
   a.st_mtimespec.tv_sec==b.st_mtimespec.tv_sec&&a.st_mtimespec.tv_nsec==b.st_mtimespec.tv_nsec&&a.st_ctimespec.tv_sec==b.st_ctimespec.tv_sec&&a.st_ctimespec.tv_nsec==b.st_ctimespec.tv_nsec;
 }
};
// Immutable, short-lived input bytes. Never used for a loose file. Each
// consumer checks its own physical descriptor identity, the usual post-read
// stamp, and every ordinary directory, unit and native code hash.
struct EntryWindow {
 struct Row {uint32_t page,mask,begin;};
 static constexpr size_t MaxBytes=32u<<20;
 std::array<FileStamp,32> stamps{};
 std::map<size_t,FileStamp> loose;
 std::vector<Row> rows;
 std::vector<std::byte> data;
 mutable std::atomic<size_t> served{},fallbacks{};

 void Append(uint32_t page,uint32_t mask,std::span<const std::byte> bytes,size_t skip=0){
  Require(mask&&skip<16384&&skip%512==0&&bytes.size()<=16384-skip&&
          (rows.empty()||rows.back().page<page),"FEX snapshot order");
  rows.push_back({page,mask,uint32_t(data.size())});
  for(unsigned bit=0;bit<32;++bit)if(mask&(1u<<bit)){
   Require(bit*512>=skip,"FEX snapshot prefix");
   const size_t start=bit*512-skip;
   Require(start<bytes.size()&&data.size()<=MaxBytes-512,"FEX snapshot bounds");
   const auto part=bytes.subspan(start,std::min<size_t>(512,bytes.size()-start));
   data.insert(data.end(),part.begin(),part.end());
   data.resize(data.size()+512-part.size());
  }
 }
 bool Copy(size_t slot,const FileStamp& part,size_t relative,std::span<std::byte> dst)const{
  const bool packed=part.physical_bytes!=0;
  if(packed){
   if(slot>=stamps.size())return false;
   auto physical=part;
   physical.value.st_size=part.physical_bytes;
   physical.offset=physical.physical_bytes=0;
   if(!(physical==stamps[slot]))return false;
  }else{
   const auto it=loose.find(slot);
   if(it==loose.end()||!(it->second==part))return false;
  }
  if(part.value.st_size<0||relative>size_t(part.value.st_size)||dst.size()>size_t(part.value.st_size)-relative)return false;
  const size_t total=packed?part.physical_bytes:size_t(part.value.st_size);
  if(part.offset>total||relative>total-part.offset)return false;
  size_t position=part.offset+relative;
  if(dst.size()>total-position)return false;
  while(!dst.empty()){
   const size_t page=(slot<<(packed?16:11))+position/16384;
   const auto it=std::lower_bound(rows.begin(),rows.end(),page,
       [](const Row& row,size_t key){return row.page<key;});
   if(it==rows.end()||it->page!=page)return false;
   const auto within=position%16384, count=std::min(dst.size(),16384-within);
   const unsigned first=within/512,last=(within+count-1)/512;
   const uint32_t required=(~uint32_t{0}<<first)&(~uint32_t{0}>>(31-last));
   if((it->mask&required)!=required)return false;
   const size_t source=it->begin+512*std::popcount(it->mask&((1u<<first)-1))+within%512;
   if(source>data.size()||count>data.size()-source)return false;
   memcpy(dst.data(),data.data()+source,count);
   position+=count;dst=dst.subspan(count);
  }
  return true;
 }
};

class OwnedDirectory {
 int fd=-1;
 static constexpr size_t NameBytes=96;
 // Readers only use pread/fstat. A lease pins the open file description
 // through eviction without duplicating the descriptor on every cache hit.
 struct Descriptor {
  int fd=-1;
  Descriptor()=default;
  Descriptor(const Descriptor&)=delete;
  ~Descriptor(){if(fd>=0)close(fd);}
 };
 using Lease=std::shared_ptr<const Descriptor>;
 struct Slot {std::array<char,NameBytes> name{};Lease file;uint64_t used{};};
 std::array<Slot,16> slots;
 bool retain;FileStamp directory_stamp;uint64_t clock{};
 std::mutex mutex;
 std::unique_ptr<const ContainerIndex> containers;
 std::atomic<uint64_t> opens{},reuses{},evictions{},invalidations{};
 static void Name(const std::string& name){Require(!name.empty()&&name.find('/')==std::string::npos&&name!="."&&name!="..","FEX file component");}
 static FileStamp StampFile(int descriptor,size_t limit){FileStamp s;auto& st=s.value;Require(!fstat(descriptor,&st)&&S_ISREG(st.st_mode)&&st.st_uid==getuid()&&st.st_nlink==1&&!(st.st_mode&0022)&&st.st_size>0&&uint64_t(st.st_size)<=limit,"FEX file ownership/size");return s;}
 FileStamp DirectoryStamp()const{FileStamp s;Require(!fstat(fd,&s.value)&&S_ISDIR(s.value.st_mode),"FEX pinned directory stamp");return s;}
 void Clear(){for(auto& slot:slots)slot.file.reset();}
 void Observe(const FileStamp& current){if(!(current==directory_stamp)){Clear();directory_stamp=current;++invalidations;}}
 struct Opened {Lease file;FileStamp stamp;};
 // Native code and its catalog belong to one logical read. Take one pinned
 // directory observation for the group, with a separate stamp per physical file.
 struct Request {const std::string& name;size_t limit;};
 template<size_t N>
 std::array<Opened,N> AcquireGroup(const std::array<Request,N>& requests){
  std::array<Opened,N> result{};
  std::array<bool,N> publish{};
  FileStamp before;
  bool cached=retain;
  for(const auto& r:requests){Name(r.name);cached=cached&&r.name.size()<NameBytes;}
  if(cached){
   std::scoped_lock lock{mutex};before=DirectoryStamp();Observe(before);
   for(size_t i=0;i<N;++i){
    for(auto& slot:slots)if(slot.file&&requests[i].name==slot.name.data()){
     result[i].file=slot.file;slot.used=++clock;++reuses;break;
    }
   }
  }
  bool changed=false;
  for(size_t i=0;i<N;++i){
   const auto& [name,limit]=requests[i];
   auto& file=result[i].file;
   if(!file){
    auto opened=std::make_shared<Descriptor>();
    constexpr int flags=O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK;
    opened->fd=openat(fd,name.c_str(),flags);
    if(opened->fd<0&&errno==EMFILE&&cached){
     std::scoped_lock lock{mutex};Clear();opened->fd=openat(fd,name.c_str(),flags);
    }
    Require(opened->fd>=0,"FEX file openat");++opens;
    file=std::move(opened);publish[i]=changed=true;
   }
   result[i].stamp=StampFile(file->fd,limit);
  }
  // An in-place mutation still has to pass the descriptor's post-read
  // fence. A rename while opening either part prevents both publications.
  if(cached&&changed){
   std::scoped_lock lock{mutex};const auto after=DirectoryStamp();Observe(after);
   if(after==before)for(size_t i=0;i<N;++i)if(publish[i]){
    const auto& name=requests[i].name;
    Slot* selected=nullptr;
    for(auto& slot:slots)if(slot.file&&name==slot.name.data()){selected=&slot;break;}
    if(!selected)for(auto& slot:slots)if(!slot.file){selected=&slot;break;}
    if(!selected)selected=&*std::min_element(slots.begin(),slots.end(),[](const auto& a,const auto& b){return a.used<b.used;});
    if(selected->file)++evictions;
    selected->file=result[i].file;selected->name.fill(0);
    memcpy(selected->name.data(),name.data(),name.size());selected->used=++clock;
   }
  }
  return result;
 }
 Opened Acquire(const std::string& name,size_t limit){
  auto single=AcquireGroup<1>({Request{name,limit}});
  return std::move(single[0]);
 }
public:
 // Includes the fixed userspace slots and a conservative descriptor allowance.
 // Loader debits this from its ORIGINAL proof budget; no second cache budget.
 static constexpr size_t RetentionBudget=64u<<10;
 explicit OwnedDirectory(const fs::path& path,bool retain_files=false):retain(retain_files){
  Require(path.is_absolute()&&fs::canonical(path)==path,"FEX directory linked/noncanonical");
  fd=open(path.c_str(),O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);Require(fd>=0,"FEX directory open");
  auto& st=directory_stamp.value;if(fstat(fd,&st)||!S_ISDIR(st.st_mode)||st.st_uid!=getuid()||(st.st_mode&0022)){close(fd);fd=-1;throw std::runtime_error("FEX directory ownership");}
 }
 // A disposable hint. Publish only under the already validated directory
 // descriptor, never follow the target, never open an existing file for write.
 static const char* HintName(bool startup){return startup?"startup-learned-v1.bin":"entry-learned-v1.bin";}
 bool PublishHint(std::span<const std::byte> data,bool startup=false)const{
  const auto tmp=".entry-learn-"+std::to_string(getpid())+"-"+std::to_string(arc4random());
  int out=openat(fd,tmp.c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
  if(out<0)return false;
  bool ok=write(out,data.data(),data.size())==ssize_t(data.size());
  ok=close(out)==0&&ok;
  if(ok&&renameat(fd,tmp.c_str(),fd,HintName(startup))==0)return true;
  unlinkat(fd,tmp.c_str(),0);return false;
 }
 ~OwnedDirectory(){Clear();if(fd>=0)close(fd);}
 OwnedDirectory(const OwnedDirectory&)=delete;
 std::array<uint64_t,5> Statistics(){std::scoped_lock lock{mutex};size_t count=0;for(const auto& slot:slots)count+=bool(slot.file);return {opens.load(),reuses.load(),evictions.load(),invalidations.load(),count};}
 class File {
  Lease file;size_t limit;FileStamp opened;size_t offset{},bytes{},slot{};
  friend class OwnedDirectory;
  File(Opened source,size_t maximum,size_t key=0):file(std::move(source.file)),limit(maximum),opened(source.stamp),slot(key){}
  File(Opened source,const ContainerIndex::Range& range):file(std::move(source.file)),limit(ContainerIndex::MaxSegmentBytes),opened(source.stamp),offset(range.offset),bytes(range.bytes),slot(range.slot){
   if(uint64_t(opened.value.st_size)!=range.physical_bytes)throw std::runtime_error("FEX container physical size");
   opened.offset=offset;opened.physical_bytes=opened.value.st_size;opened.value.st_size=bytes;
  }
  std::vector<std::byte> ReadBytes(size_t offset,size_t count,const FileStamp& expected,const EntryWindow* window=nullptr)const{
   Require(expected.offset==this->offset&&(!bytes||uint64_t(expected.value.st_size)==bytes)&&expected.value.st_size>0&&uint64_t(expected.value.st_size)<=limit&&offset<=size_t(expected.value.st_size)&&count<=size_t(expected.value.st_size)-offset,"FEX range bounds");
   std::vector<std::byte> data(count);size_t done=0;
   if(window){
    if(window->Copy(slot,expected,offset,data)){
     ++window->served;
     return data;
    }
    // A miss anywhere, including a partially covered range, re-reads
    // the entire request via the original descriptor.
    ++window->fallbacks;
   }
   BbAudit::Scope read_span{99,count,200000};
   while(done<count){const auto n=pread(file->fd,data.data()+done,count-done,off_t(this->offset+offset+done));if(n<0&&errno==EINTR)continue;Require(n>0,"FEX short range read");done+=size_t(n);}
   return data;
  }
 public:
  File(int parent,const std::string& name,size_t maximum):limit(maximum){
   Name(name);
   auto descriptor=std::make_shared<Descriptor>();
   descriptor->fd=openat(parent,name.c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
   Require(descriptor->fd>=0,"FEX file openat");
   file=std::move(descriptor);opened=Stamp();
  }
  File(const File&)=delete;
  size_t Slot()const{return slot;}
  FileStamp OpenedStamp()const{return opened;}
  FileStamp Stamp()const{auto stamp=StampFile(file->fd,limit);if(bytes){stamp.offset=offset;stamp.physical_bytes=stamp.value.st_size;stamp.value.st_size=bytes;}return stamp;}
  std::vector<std::byte> ReadRange(size_t offset,size_t count,const FileStamp& expected,const EntryWindow* window=nullptr)const{
   // The supplied stamp came from this opened descriptor. Repeating fstat
   // immediately before pread adds no protection: the post-read stamp also
   // detects replacement/truncation/writes since that original observation.
   auto data=ReadBytes(offset,count,expected,window);
   Require(Stamp()==expected,"FEX file changed during range read");return data;
  }
  template<class Select>std::vector<std::byte> ReadSelectedRange(size_t prefix_bytes,const FileStamp& expected,Select&& select,const EntryWindow* window=nullptr)const{
   // Decode the authenticated routing prefix privately, then check the SAME
   // initial stamp after BOTH reads. The final check covers changes during
   // prefix decoding too; no intermediate fstat is needed. The callback must
   // not publish its prefix-derived state before this operation returns.
   // Release prefix storage before allocating the selected payload.
   const auto range=[&]{auto prefix=ReadBytes(0,prefix_bytes,expected,window);return select(std::span<const std::byte>{prefix});}();
   return ReadRange(range.first,range.second,expected,window);
  }
 };
 File Open(const std::string& name,size_t maximum){return File(Acquire(name,maximum),maximum);}
 // Configure once before publishing the loader; a failed optional index leaves
 // the unchanged loose-file path available to the caller.
 void ConfigureContainers(std::vector<std::byte> raw,const Directory& directory,const Digest& digest){containers=std::make_unique<const ContainerIndex>(std::move(raw),directory,digest);}
 const ContainerIndex* Containers()const{return containers.get();}
 size_t ContainerBytes()const{return containers?containers->Bytes():0;}
 bool HasPackedPart(size_t shard,bool catalog,size_t bytes)const{
  return containers&&containers->Resolve(shard,catalog,bytes).has_value();
 }
 File OpenPart(size_t shard,bool catalog,const std::string& legacy,size_t bytes,size_t maximum,bool packed=true){
  Require(bytes&&bytes<=maximum,"FEX logical file size");
  if(packed&&containers)if(const auto part=containers->Resolve(shard,catalog,bytes))return File(Acquire(part->name,ContainerIndex::MaxSegmentBytes),*part);
  return File(Acquire(legacy,maximum),maximum,2*shard+size_t(catalog));
 }
 struct PagedFiles {File native,catalog;};
 PagedFiles OpenPaged(size_t shard,const std::string& code,size_t bytes,
                      const std::string& units,size_t unit_bytes,bool packed){
  constexpr size_t maximum=BbCpuCache::PrefixBytes+(16u<<20),catalog_max=16u<<20;
  Require(bytes&&bytes<=maximum&&unit_bytes&&unit_bytes<=catalog_max,"FEX paged size");
  if(packed&&containers){
   const auto native=containers->Resolve(shard,false,bytes);
   const auto catalog=containers->Resolve(shard,true,unit_bytes);
   if(native&&catalog&&native->slot==catalog->slot){
    // One pinned file and one opening stamp for the pair. Each logical
    // range keeps its own bounds, post-read stamp check and content proof.
    auto opened=Acquire(native->name,ContainerIndex::MaxSegmentBytes);
    return {File(opened,*native),File(std::move(opened),*catalog)};
   }
   return {OpenPart(shard,false,code,bytes,maximum),OpenPart(shard,true,units,unit_bytes,catalog_max)};
  }
  auto pair=AcquireGroup<2>({Request{code,maximum},Request{units,catalog_max}});
  return {File(std::move(pair[0]),maximum,2*shard),File(std::move(pair[1]),catalog_max,2*shard+1)};
 }
};
static_assert(sizeof(OwnedDirectory)<=OwnedDirectory::RetentionBudget);
inline void Preserve(const fs::path& path){
 static std::atomic<uint64_t> sequence{};
 for(unsigned attempt=0;attempt<1024;++attempt){
  auto backup=fs::path(path.string()+".previous-"+std::to_string(getpid())+"-"+std::to_string(sequence.fetch_add(1)));
  if(!link(path.c_str(),backup.c_str())){Require(!unlink(path.c_str()),"FEX preserved path unlink");return;}
  Require(errno==EEXIST,"FEX preserve previous product");
 }throw std::runtime_error("FEX backup name budget");
}
inline std::vector<std::byte> Read(const fs::path& path,size_t limit){
 Require(path.is_absolute()&&fs::canonical(path)==path,"FEX disk input linked/noncanonical");
 const int fd=open(path.c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC);Require(fd>=0,"FEX disk input open");
 struct Guard{int fd;~Guard(){close(fd);}} guard{fd};struct stat before{},after{};
 Require(fstat(fd,&before)==0&&S_ISREG(before.st_mode)&&before.st_uid==getuid()&&before.st_nlink==1&&!(before.st_mode&0022)&&before.st_size>0&&uint64_t(before.st_size)<=limit,"FEX disk input ownership/size");
 std::vector<std::byte> bytes(size_t(before.st_size));size_t done=0;
 while(done<bytes.size()){const auto n=read(fd,bytes.data()+done,bytes.size()-done);if(n<0&&errno==EINTR)continue;Require(n>0,"FEX disk short read");done+=size_t(n);}
 Require(fstat(fd,&after)==0&&before.st_dev==after.st_dev&&before.st_ino==after.st_ino&&before.st_size==after.st_size&&before.st_mtimespec.tv_sec==after.st_mtimespec.tv_sec&&before.st_mtimespec.tv_nsec==after.st_mtimespec.tv_nsec&&before.st_ctimespec.tv_sec==after.st_ctimespec.tv_sec&&before.st_ctimespec.tv_nsec==after.st_ctimespec.tv_nsec,"FEX disk input changed");return bytes;
}
inline void Publish(const fs::path& path,std::span<const std::byte> bytes){
 Require(path.is_absolute()&&fs::canonical(path.parent_path())==path.parent_path(),"FEX output parent linked");
 auto temp=path;temp+=".new-"+std::to_string(getpid());int fd=open(temp.c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);Require(fd>=0,"FEX fresh output unavailable");
 try{size_t at=0;while(at<bytes.size()){const auto n=write(fd,bytes.data()+at,bytes.size()-at);if(n<0&&errno==EINTR)continue;Require(n>0,"FEX short output write");at+=size_t(n);}Require(fsync(fd)==0,"FEX output sync");close(fd);fd=-1;Require(link(temp.c_str(),path.c_str())==0,"FEX output preserves existing product");unlink(temp.c_str());}
 catch(...){if(fd>=0)close(fd);unlink(temp.c_str());throw;}
}
}
