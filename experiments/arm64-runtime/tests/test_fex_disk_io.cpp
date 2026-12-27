// Descriptor reuse must preserve namespace continuity and actual-file admission.
#include <sys/stat.h>
#include <atomic>
static std::atomic<size_t> stat_calls{};
static int CountedStat(int fd,struct stat* out){++stat_calls;return fstat(fd,out);}
#define fstat(...) CountedStat(__VA_ARGS__)
#include "fex_disk_io.h"
#undef fstat
#include "fex_entry_pages.h"
#include <cassert>
#include <thread>
#include <sys/resource.h>
using namespace BbFexDisk;
static void Write(const fs::path& p,char value){int fd=open(p.c_str(),O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW,0600);assert(fd>=0);assert(write(fd,&value,1)==1&&!fsync(fd));close(fd);}
static void WriteData(const fs::path& p,const char* value){int fd=open(p.c_str(),O_WRONLY|O_CREAT|O_TRUNC|O_NOFOLLOW,0600);assert(fd>=0);const auto n=strlen(value);assert(write(fd,value,n)==ssize_t(n)&&!fsync(fd));close(fd);}
static char Get(OwnedDirectory& root,const std::string& name){auto file=root.Open(name,1024);auto data=file.ReadRange(0,1,file.OpenedStamp());assert(data.size()==1);return char(data[0]);}
template<class F>static void Refuses(F&& f){bool refused=false;try{f();}catch(const std::exception&){refused=true;}assert(refused);}
static int Containers(const fs::path& root,const std::string& operation){
 auto raw=Read(root/"directory.bin",MaxDirectoryBytes);Digest key{},digest{};memcpy(key.data(),raw.data()+16,32);memcpy(digest.data(),raw.data()+raw.size()-32,32);
 const bool real=operation=="real-verify";uint64_t image_bytes=16384;if(real){assert(raw.size()>=104);memcpy(&image_bytes,raw.data()+8,8);}
 const auto directory=Decode(raw,key,image_bytes);OwnedDirectory files(root,true);
 files.ConfigureContainers(Read(root/"container-index.bin",ContainerIndex::MaxBytes),directory,digest);
 assert(files.ContainerBytes()>0&&files.ContainerBytes()<(2u<<20)-OwnedDirectory::RetentionBudget);
 if(operation=="snapshot"){std::puts("SNAPSHOT READY");std::fflush(stdout);assert(std::getchar()=='\n');}
 FileStamp first{};bool had_first=false;size_t count=0;
 for(size_t shard=0;shard<directory.shards.size();++shard){
  const auto& row=directory.shards[shard];
  for(bool catalog:{false,true}){
   const auto bytes=catalog?row.catalog_bytes:row.file_bytes;if(!bytes)continue;
   const auto name=catalog?"units-shard-"+[&]{std::string hex;for(auto b:row.catalog_hash){hex+="0123456789abcdef"[b>>4];hex+="0123456789abcdef"[b&15];}return hex;}()+".becc.bin":Filename(row.seeds);
   auto file=files.OpenPart(shard,catalog,name,bytes,16u<<20);const auto observed=file.OpenedStamp();assert(uint64_t(observed.value.st_size)==bytes&&observed.physical_bytes>bytes&&observed.offset>=40);
   const auto data=file.ReadRange(0,bytes,observed);assert(BbCpuCache::Hash(catalog&&row.catalog_root_bytes?std::span<const std::byte>{data}.first(row.catalog_root_bytes):std::span<const std::byte>{data})==(catalog?row.catalog_hash:row.hash));++count;
   if(!catalog&&!real){if(had_first)assert(!(first==observed));else{first=observed;had_first=true;}}
   Refuses([&]{file.ReadRange(bytes,1,observed);});Refuses([&]{file.ReadRange(SIZE_MAX,1,observed);});
   auto wrong=observed;wrong.offset+=16;Refuses([&]{file.ReadRange(0,1,wrong);});
   auto selected=file.ReadSelectedRange(2,observed,[](auto prefix){assert(prefix.size()==2);return std::pair<size_t,size_t>{2,3};});assert(std::equal(selected.begin(),selected.end(),data.begin()+2));
   // Disabling the optimization selects the exact original loose name. The
   // caller may use this after a packed read fails, before requesting JIT.
   if(!real&&fs::exists(root/name)){auto loose=files.OpenPart(shard,catalog,name,bytes,16u<<20,false);assert(!loose.OpenedStamp().physical_bytes&&loose.ReadRange(0,bytes,loose.OpenedStamp())==data);}
  }
 }
 assert(count);const auto statistics=files.Statistics();assert(statistics[0]<=32&&statistics[4]<=16);
 // A new snapshot must not overwrite a previously valid routing snapshot on
 // parse failure; old immutable packs and the current reader remain usable.
 auto bad=Read(root/"container-index.bin",ContainerIndex::MaxBytes);bad.back()^=std::byte{1};Refuses([&]{files.ConfigureContainers(std::move(bad),directory,digest);});
 if(operation=="mutate"){
  const auto& row=directory.shards.front();auto file=files.OpenPart(0,false,Filename(row.seeds),row.file_bytes,16u<<20);const auto observed=file.OpenedStamp();
  const auto encoded=Read(root/"container-index.bin",ContainerIndex::MaxBytes);ContainerIndex index(encoded,directory,digest);const auto range=index.Resolve(0,false,row.file_bytes);assert(range);
  const auto path=root/range->name;int fd=open(path.c_str(),O_RDWR|O_NOFOLLOW);assert(fd>=0);char value='x';assert(pwrite(fd,&value,1,observed.offset)==1);close(fd);
  Refuses([&]{file.ReadRange(0,1,observed);});
 }
 std::printf("PASS Python-published container ranges=%zu opens=%llu reuses=%llu retained=%llu index_bytes=%zu operation=%s\n",count,(unsigned long long)statistics[0],(unsigned long long)statistics[1],(unsigned long long)statistics[4],files.ContainerBytes(),operation.c_str());
 return 0;
}
static void PackedPair(const fs::path& root,bool split){
 Directory directory{};directory.shards.push_back({1,1,{},{},1});
 const size_t packs=split?2:1,route=88+40*packs;
 std::vector<std::byte> index(route+16+32);
 memcpy(index.data(),"BFXPACK1",8);
 index[72]=std::byte{1};index[80]=std::byte(packs);
 for(size_t slot=0;slot<packs;++slot){
  index[88+40*slot]=std::byte(slot);
  index[120+40*slot]=std::byte{65};
 }
 index[route]=std::byte{48};index[route+8]=std::byte{64};index[route+15]=std::byte(split);
 const auto digest=BbCpuCache::Hash(std::span<const std::byte>(index).first(index.size()-32));
 memcpy(index.data()+index.size()-32,digest.data(),32);
 OwnedDirectory files(root,true);files.ConfigureContainers(std::move(index),directory,{});
 const auto path=root/files.Containers()->Resolve(0,false,1)->name;
 const auto catalog=root/files.Containers()->Resolve(0,true,1)->name;
 std::string bytes(65,'_');bytes[48]='a';bytes[64]=split?'_':'b';WriteData(path,bytes.c_str());
 if(split){bytes[64]='b';WriteData(catalog,bytes.c_str());}
 auto open_pair=[&]{return files.OpenPaged(0,"one",1,"two",1,true);};
 auto cold=open_pair();
 assert(files.Statistics()[0]==packs);
 stat_calls=0;
 auto pair=open_pair();
 assert(stat_calls==(split?4:2));
 const auto a=pair.native.OpenedStamp(),b=pair.catalog.OpenedStamp();
 assert(a.offset==48&&b.offset==64&&!(a==b));
 assert(pair.catalog.ReadRange(0,1,b)[0]==std::byte{'b'});
 assert(pair.native.ReadRange(0,1,a)[0]==std::byte{'a'});
 assert(stat_calls==(split?6:4));
 Refuses([&]{pair.native.ReadRange(0,1,b);});
 if(!split){
  const auto& layout=*files.Containers();
  EntryPhase first;
  first.Load(files,layout,true,false);
  assert(!first.pages&&first.learner&&first.learner->Begin()==32256);
  first.learner->Add(pair.native.Slot(),a,0,1);
  first.Observe(34815,root,files,layout);
  assert(!fs::exists(root/OwnedDirectory::HintName(true)));
  first.Observe(34816,root,files,layout);
  EntryPhase warm;
  warm.Load(files,layout,true,true);
  assert(warm.pages&&!warm.learner);
  warm.Observe(31231,root,files,layout);
  assert(!warm.pages->Snapshot());
  warm.Observe(31232,root,files,layout);
  for(int i=0;i<2000&&!warm.pages->Snapshot();++i)usleep(1000);
  auto snapshot=warm.pages->Snapshot();
  assert(snapshot&&pair.native.ReadRange(0,1,a,snapshot.get())[0]==std::byte{'a'}&&snapshot->served==1);
  warm.Observe(35072,root,files,layout);
  assert(!warm.pages->Snapshot());
  // A correctly checksummed startup hint cannot replace the scene hint.
  fs::rename(root/OwnedDirectory::HintName(true),root/OwnedDirectory::HintName(false));
  EntryPhase wrong,quick;
  wrong.Load(files,layout,false,false);
  quick.Load(files,layout,true,true);
  assert(!wrong.pages&&wrong.learner&&wrong.learner->Begin()==53760);
  assert(!quick.pages&&!quick.learner);
  fs::remove(root/OwnedDirectory::HintName(false));
  std::puts("PASS packed startup learning, retirement, phase mismatch and quick restart");
 }
 Write(path,'x');
 Refuses([&]{pair.native.ReadRange(0,1,a);});
 if(!split)Refuses([&]{pair.catalog.ReadRange(0,1,b);});
 Refuses([&]{open_pair();});
 fs::remove(path);if(split)fs::remove(catalog);
}
static void HintAdmission(){
 // One indexed pack with one full page and a short final page.
 std::vector<std::byte> raw(88+40+32);
 auto seal=[](auto& bytes){
  auto digest=BbCpuCache::Hash(std::span<const std::byte>{bytes}.first(bytes.size()-32));
  memcpy(bytes.data()+bytes.size()-32,digest.data(),32);
 };
 memcpy(raw.data(),"BFXPACK1",8);raw[80]=std::byte{1};raw[120]=std::byte{1};raw[121]=std::byte{64};
 seal(raw);
 ContainerIndex index(raw,Directory{},Digest{});
 assert(index.PageRange(1,16384).bytes==1);
 std::vector<std::byte> hint(44+8+32);
 memcpy(hint.data(),"BFXHINT1",8);memcpy(hint.data()+8,raw.data()+raw.size()-32,32);
 hint[40]=std::byte{1};hint[48]=std::byte{1};seal(hint);
 auto plan=EntryPages::Decode(hint,index);
 assert(plan.trigger==1&&plan.pages==std::vector<uint32_t>({0,1}));
 auto bad=[&](size_t at,unsigned char value){
  auto copy=hint;copy[at]=std::byte{value};seal(copy);
  Refuses([&]{EntryPages::Decode(copy,index);});
 };
 bad(0,0);bad(8,std::to_integer<unsigned char>(hint[8])^1);bad(40,0);
 bad(48,0);bad(48,2);bad(50,1);
 hint.back()^=std::byte{1};Refuses([&]{EntryPages::Decode(hint,index);});
 hint.resize(76);seal(hint);Refuses([&]{EntryPages::Decode(hint,index);});
 hint.resize(EntryPages::MaxBytes+4);seal(hint);Refuses([&]{EntryPages::Decode(hint,index);});
 // A truncated physical tail permits just the first 512-byte block.
 hint.assign(44+16+32,std::byte{});
 memcpy(hint.data(),"BFXHINT2",8);memcpy(hint.data()+8,raw.data()+raw.size()-32,32);
 hint[40]=std::byte{1};hint[48]=std::byte{1};hint[52]=std::byte{1};hint[56]=std::byte{1};seal(hint);
 assert(EntryPages::Decode(hint,index).retained==1024);
 bad(48,0);bad(56,2);bad(52,0);
 hint.resize(hint.size()-4);seal(hint);Refuses([&]{EntryPages::Decode(hint,index);});

 EntryWindow snapshot;
 FileStamp part{};
 part.value.st_ino=303;part.value.st_size=20000;part.physical_bytes=32768;part.offset=48;
 snapshot.stamps[1].value.st_ino=303;snapshot.stamps[1].value.st_size=32768;
 std::vector<std::byte> page(16384,std::byte{7});
 snapshot.Append(65536,0x80000005u,page);
 page[0]=std::byte{9};snapshot.Append(65537,1,page);
 std::vector<std::byte> out(16);
 assert(snapshot.Copy(1,part,16384-48-8,out)&&out[7]==std::byte{7}&&out[8]==std::byte{9});
 assert(snapshot.Copy(1,part,1024-48,out)&&out[0]==std::byte{7});
 assert(!snapshot.Copy(1,part,512-48-8,out)); // partly missing
 assert(!snapshot.Copy(1,part,512-48,out));
 assert(!snapshot.Copy(0,part,0,out));
 ++part.value.st_ino;assert(!snapshot.Copy(1,part,0,out));
 --part.value.st_ino;++part.value.st_mtimespec.tv_nsec;
 assert(!snapshot.Copy(1,part,0,out));
 // BFXHINT3 may address more pages but requests at most 64 MiB of
 // subranges and keeps at most 32 MiB. Earlier limits remain unchanged.
 auto wide=raw;
 const uint64_t pack_size=8192ull*16384;
 memcpy(wide.data()+120,&pack_size,8);seal(wide);
 ContainerIndex wide_index(wide,Directory{},Digest{});
 auto plan_for=[&](char kind,uint32_t count,uint32_t mask){
  std::vector<std::byte> bytes(76+8*size_t(count));
  memcpy(bytes.data(),"BFXHINT3",8);bytes[7]=std::byte(kind);
  memcpy(bytes.data()+8,wide.data()+wide.size()-32,32);bytes[40]=std::byte{1};
  for(uint32_t i=0;i<count;++i){
   memcpy(bytes.data()+44+8*i,&i,4);memcpy(bytes.data()+48+8*i,&mask,4);
  }
  seal(bytes);return EntryPages::Decode(bytes,wide_index);
 };
 assert(plan_for('3',8192,0xff).retained==32u<<20);
 Refuses([&]{plan_for('3',8192,0x1ff);});
 Refuses([&]{plan_for('3',4097,0x80000001u);});
 Refuses([&]{plan_for('2',4096,0x1ff);});
 Refuses([&]{plan_for('2',4097,1);});
 Refuses([&]{plan_for('3',8193,1);});
 const auto bounds=EntryPages::Bounds(0x80000002u,16384);
 assert(bounds.first==512&&bounds.second==15872);
 assert(EntryPages::Bounds(2,513).second==1);
 Refuses([&]{(void)EntryPages::Bounds(0,512);});
 EntryWindow sparse;
 sparse.stamps[1]=snapshot.stamps[1];
 --part.value.st_mtimespec.tv_nsec;
 sparse.Append(65536,0x80000002u,std::span<const std::byte>{page}.subspan(512),512);
 assert(sparse.Copy(1,part,512-48,out)&&out[0]==std::byte{7});
 assert(!sparse.Copy(1,part,512-49,out));
 assert(!sparse.Copy(1,part,SIZE_MAX,out));
 assert(!sparse.Copy(1,part,19999,out));
 std::puts("PASS narrow QA reads, byte limits, mask holes and logical boundaries");
 std::puts("PASS compact QA entry blocks, crossing reads, holes and stale descriptors");
 std::puts("PASS bounded entry hints, identity, ordering, digest and page bounds");
}
int main(int argc,char** argv){
 HintAdmission();
 if(argc>=2)return Containers(argv[1],argc>=3?argv[2]:"verify");
 char path[]="/private/tmp/fex-disk-io-XXXXXX";assert(mkdtemp(path));const fs::path root=path;
 try{
  {
   Directory d{};d.shards.resize(1);d.shards[0].file_bytes=18000;
   LooseLayout layout{d,{}};
   auto name=Filename(d.shards[0].seeds);
   Publish(root/name,std::vector<std::byte>(18000,std::byte{3}));
   OwnedDirectory files(root);
   auto f=files.OpenPart(0,false,name,18000,18000);
   EntryLearner learner;
   learner.Add(f.Slot(),f.OpenedStamp(),16380,10);
   learner.Add(f.Slot(),f.OpenedStamp(),16385,2);
   learner.Save(files,layout);
   auto raw=Read(root/"entry-learned-v1.bin",EntryPages::MaxBytes);
   auto plan=EntryPages::Decode(raw,layout);
   assert(plan.retained==1024&&plan.pages.size()==2);
   EntryReadAhead read(std::move(plan));
   read.Observe(EntryLearner::Trigger,root,layout);
   std::shared_ptr<const EntryWindow> window;
   for(int i=0;i<500&&!window;++i){
    std::this_thread::sleep_for(std::chrono::milliseconds(2));window=read.Snapshot();
   }
   assert(window&&f.ReadRange(16380,10,f.OpenedStamp(),window.get())[1]==std::byte{3}&&window->served==1);
   assert(f.ReadRange(0,2,f.OpenedStamp(),window.get())[1]==std::byte{3}&&window->fallbacks==1);
   read.Observe(EntryLearner::Trigger+3840,root,layout);
   auto wrong=layout;memset(wrong.digest.data(),1,32);
   Refuses([&]{EntryPages::Decode(raw,wrong);});
   fs::remove(root/name);fs::remove(root/"entry-learned-v1.bin");
   std::puts("PASS learned loose hints, retirement, stale directory and coverage");
  }
  PackedPair(root,false);PackedPair(root,true);
  std::puts("PASS shared and split packed file stamps, bounds and mutation");
  Write(root/"one",'a');Write(root/"two",'b');
  {
   OwnedDirectory paired(root,true);
   stat_calls=0;
   auto cold=paired.OpenPaged(7,"one",1,"two",1,false);
   assert(stat_calls==4&&cold.native.Slot()==14&&cold.catalog.Slot()==15);
   stat_calls=0;
   auto warm=paired.OpenPaged(7,"one",1,"two",1,false);
   assert(stat_calls==3&&paired.Statistics()[1]==2);
   assert(warm.native.ReadRange(0,1,warm.native.OpenedStamp()).size()==1);
   assert(warm.catalog.ReadRange(0,1,warm.catalog.OpenedStamp()).size()==1&&stat_calls==5);
   fs::rename(root/"two",root/"two.old");Write(root/"two",'z');
   auto replaced=paired.OpenPaged(7,"one",1,"two",1,false);
   assert(replaced.catalog.ReadRange(0,1,replaced.catalog.OpenedStamp())[0]==std::byte{'z'});
   Write(root/"two",'w');
   Refuses([&]{replaced.catalog.ReadRange(0,1,replaced.catalog.OpenedStamp());});
   fs::rename(root/"two.old",root/"two");
   Refuses([&]{paired.OpenPaged(7,"one",1,"../two",1,false);});
  }
  OwnedDirectory baseline(root),cached(root,true);
  for(size_t n=0;n<1000;++n)for(auto name:{"one","two"})assert(Get(baseline,name)==Get(cached,name));
  assert(baseline.Statistics()[0]==2000&&cached.Statistics()[0]==2&&cached.Statistics()[1]==1998&&cached.Statistics()[4]==2);
  // In-place mutation does not change the directory. Fresh fstat and post-read
  // checks still detect it, even though the descriptor itself was retained.
  auto before=cached.Open("one",1024);const auto stamp=before.OpenedStamp();Write(root/"one",'c');
  Refuses([&]{before.ReadRange(0,1,stamp);});auto fresh=cached.Open("one",1024);assert(!(fresh.OpenedStamp()==stamp)&&Get(cached,"one")=='c');
  // Atomic replacement can retain the old inode under a backup name. The next
  // acquisition must see the CURRENT named file, never that still-valid inode.
  fs::rename(root/"one",root/"one.previous");Write(root/"one",'d');assert(Get(cached,"one")=='d'&&cached.Statistics()[3]>0);
  fs::rename(root/"two",root/"two.previous");assert(symlink("one",(root/"two").c_str())==0);Refuses([&]{Get(cached,"two");});fs::remove(root/"two");fs::rename(root/"two.previous",root/"two");assert(Get(cached,"two")=='b');
  // Retention never grants ownership, link, regular-file or size admission.
  assert(link((root/"one").c_str(),(root/"alias").c_str())==0);Refuses([&]{Get(cached,"one");});fs::remove(root/"alias");assert(Get(cached,"one")=='d');
  assert(chmod((root/"one").c_str(),0620)==0);Refuses([&]{Get(cached,"one");});assert(chmod((root/"one").c_str(),0600)==0);
  Refuses([&]{cached.Open("one",0);});Refuses([&]{Get(cached,"../one");});assert(mkfifo((root/"fifo").c_str(),0600)==0);Refuses([&]{Get(cached,"fifo");});
  for(size_t i=0;i<40;++i)Write(root/("part-"+std::to_string(i)),char(i));
  std::thread a([&]{for(size_t n=0;n<1000;++n)assert(Get(cached,"part-"+std::to_string(n%40))==char(n%40));});
  std::thread b([&]{for(size_t n=0;n<1000;++n)assert(Get(cached,"part-"+std::to_string((n+7)%40))==char((n+7)%40));});a.join();b.join();
  assert(cached.Statistics()[4]<=16&&cached.Statistics()[2]>0);
  // Eviction drops the slot, not an in-flight reader. Its independent
  // post-read stamp still protects it from writes after eviction.
  {
   auto pinned=cached.Open("part-0",1024);
   for(size_t i=1;i<40;++i)Get(cached,"part-"+std::to_string(i));
   assert(pinned.ReadRange(0,1,pinned.OpenedStamp())[0]==std::byte{0});
   Write(root/"part-0",'x');
   Refuses([&]{pinned.ReadRange(0,1,pinned.OpenedStamp());});
   Write(root/"part-0",0);
  }
  // A low per-process fd ceiling must release retained descriptors rather
  // than making the optimization a new prerequisite for a valid read.
  struct rlimit saved{};assert(!getrlimit(RLIMIT_NOFILE,&saved));auto restricted=saved;restricted.rlim_cur=24;assert(!setrlimit(RLIMIT_NOFILE,&restricted));
  for(size_t n=0;n<40;++n)assert(Get(cached,"part-"+std::to_string(n))==char(n));
  std::vector<int> fillers;for(;;){int fd=open("/dev/null",O_RDONLY|O_CLOEXEC);if(fd<0)break;fillers.push_back(fd);}assert(errno==EMFILE);
  // With no spare descriptor, a hot hit still works without shedding
  // slots. A subsequent cold miss must shed them and retry openat.
  const auto full=cached.Statistics();
  assert(Get(cached,"part-39")==char(39));
  assert(cached.Statistics()[1]==full[1]+1&&cached.Statistics()[4]==full[4]);
  assert(Get(cached,"part-0")==char(0)&&cached.Statistics()[4]<16);
  for(int fd:fillers)close(fd);assert(!setrlimit(RLIMIT_NOFILE,&saved));
  // Root-selected metadata reads need one final stamp, covering both reads
  // and the selector. No prefix-derived proof may escape before that check.
  WriteData(root/"selected","abcd");
  {
   auto file=cached.Open("selected",1024);const auto observed=file.OpenedStamp();
   const auto previous=stat_calls.load();auto prefix=file.ReadRange(0,2,observed);auto tail=file.ReadRange(2,2,observed);assert(stat_calls-previous==2);
   const auto current=stat_calls.load();auto selected=file.ReadSelectedRange(2,observed,[&](std::span<const std::byte> bytes){assert(bytes.size()==prefix.size()&&std::equal(bytes.begin(),bytes.end(),prefix.begin()));return std::pair<size_t,size_t>{2,2};});
   assert(selected==tail&&stat_calls-current==1);
   Refuses([&]{file.ReadSelectedRange(5,observed,[](auto){return std::pair<size_t,size_t>{0,1};});});
   Refuses([&]{file.ReadSelectedRange(2,observed,[](auto){return std::pair<size_t,size_t>{4,1};});});
   Refuses([&]{file.ReadSelectedRange(2,observed,[](auto){return std::pair<size_t,size_t>{SIZE_MAX,1};});});
   Refuses([&]{file.ReadSelectedRange(2,observed,[](auto)->std::pair<size_t,size_t>{throw std::runtime_error("selector refused");});});
  }
  for(const auto replacement:{"zbcd","abzd","a"}){
   WriteData(root/"selected","abcd");auto file=cached.Open("selected",1024);const auto observed=file.OpenedStamp();bool returned=false;
   Refuses([&]{auto data=file.ReadSelectedRange(2,observed,[&](auto){WriteData(root/"selected",replacement);return std::pair<size_t,size_t>{2,2};});returned=true;});assert(!returned);
  }
  const auto stats=cached.Statistics();std::printf("PASS current names, mutations, links, ownership/mode, type, bounds, concurrency and fd pressure; opens=%llu reuses=%llu retained=%llu\n",(unsigned long long)stats[0],(unsigned long long)stats[1],(unsigned long long)stats[4]);
 }catch(...){fs::remove_all(root);throw;}
 fs::remove_all(root);return 0;
}
