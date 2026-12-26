// SPDX-License-Identifier: MIT
// The existing FEX compiler and FXCC serializer consume the real mapped image.
// Never execute guest code during preparation, and never invent an IR recipe.
#pragma once
#include "fex_disk_loader.h"
#include "fex_batch_partitions.h"
#include <cstdlib>
#include <fstream>
#include <map>
// Packaging marker for an offline scheduling policy, not a guest ABI change.
extern "C" __attribute__((used)) inline const unsigned char bb_fex_preparation_policy_3=3;
extern "C" __attribute__((used)) inline const unsigned char bb_fex_bounded_compaction_1=1;
namespace BbFexDisk {
inline void EnsureCatalog(const fs::path& output,Shard& meta,const BbCpuCache::Identity& identity,
 std::span<const std::pair<uint64_t,uint64_t>> sections,uint64_t image,
 std::span<const std::byte> supplied={},const BbCacheValidation::Validated* validated=nullptr){
 if(!meta.file_bytes)return;
 if(meta.catalog_root_bytes){struct stat st{};const auto p=output/CatalogFilename(meta.catalog_hash);
  if(!lstat(p.c_str(),&st)&&S_ISREG(st.st_mode)&&st.st_uid==getuid()&&st.st_nlink==1&&!(st.st_mode&0022)&&uint64_t(st.st_size)==meta.catalog_bytes)return;
 }
 std::shared_ptr<VerifiedShard> previous;
 if(supplied.empty()&&meta.catalog_bytes&&!meta.catalog_root_bytes){
  try{auto data=Read(output/CatalogFilename(meta.catalog_hash),16u<<20);previous=DecodeCatalog(data,meta,BbCpuCache::Key(identity),{image,sections,GIT_HASH});}catch(const std::exception&){}
 }
 std::vector<std::byte> owned;std::optional<BbCacheValidation::Validated> checked;
 if(!previous){
  if(supplied.empty()){owned=Read(output/Filename(meta.seeds),BbCpuCache::PrefixBytes+(16u<<20));supplied=owned;}
  Require(supplied.size()==meta.file_bytes&&BbCpuCache::Hash(supplied)==meta.hash,"FEX catalog producer shard checksum");
  if(!validated){auto raw=BbCpuCache::Check(supplied,identity);checked=BbCacheValidation::Validate(raw,{image,sections,GIT_HASH});Require(bool(checked),"FEX catalog producer FXCC validation");validated=&*checked;}
  previous=std::make_shared<VerifiedShard>(MakeCatalog(supplied,*validated));
 }
 std::vector<std::byte> bytes;
 try{auto paged=EncodePagedCatalog(*previous,meta,BbCpuCache::Key(identity),image,GIT_HASH);meta.catalog_root_bytes=paged.root_bytes;meta.catalog_hash=paged.hash;bytes=std::move(paged.bytes);}
 catch(const std::runtime_error& error){
  if(std::string_view(error.what())!="FEX paged catalog budget")throw;
  // An oversized expanded catalog keeps the original bounded flat format.
  bytes=EncodeCatalog(*previous,meta,BbCpuCache::Key(identity),image,GIT_HASH);meta.catalog_root_bytes=0;meta.catalog_hash=BbCpuCache::Hash(bytes);
  std::fprintf(stderr,"FEX PREPARE paged catalog exceeds budget; verified flat catalog retained\n");
 }
 meta.catalog_bytes=bytes.size();
 const auto path=output/CatalogFilename(meta.catalog_hash);
 if(fs::exists(path)){try{if(Read(path,16u<<20)==bytes)return;}catch(const std::exception&){}Preserve(path);}
 Publish(path,bytes);
}
inline constexpr size_t MaxPlanBytes=16+4000000*8;
inline uint64_t PlanCount(std::span<const std::byte> raw){
 Require(raw.size()>=16&&!memcmp(raw.data(),"BFXPLAN1",8),"FEX preparation plan");
 uint64_t count{};memcpy(&count,raw.data()+8,8);Require(count&&count<=4000000&&raw.size()==16+count*8,"FEX entry plan budget");
 return count;
}
inline std::vector<uint64_t> Plan(std::span<const std::byte> raw,uint64_t image){
 const auto count=PlanCount(raw);
 std::vector<uint64_t> entries(count);memcpy(entries.data(),raw.data()+16,count*8);
 for(size_t i=0;i<entries.size();++i)Require(entries[i]<image&&(!i||entries[i]>entries[i-1]),"FEX entry plan order/range");return entries;
}
inline std::set<size_t> RepairRequests(std::span<const std::byte> raw){
 Require(raw.size()%8==0,"FEX repair request shape");std::set<size_t> repairs;
 for(size_t at=0;at<raw.size();at+=8){uint64_t n;memcpy(&n,raw.data()+at,8);repairs.insert(n);}
 return repairs;
}
inline std::string RepairDigest(std::span<const std::byte> bytes){
 constexpr char hex[]="0123456789abcdef";std::string result;
 for(auto n:BbCpuCache::Hash(bytes)){result+=hex[n>>4];result+=hex[n&15];}
 return result;
}
inline std::optional<uint64_t> RepairOnly(OwnedDirectory& files,const fs::path& plan,const fs::path& output,
 const BbCpuCache::Identity& identity,std::span<const std::pair<uint64_t,uint64_t>> sections,uintptr_t base,
 uint64_t image,size_t shard_limit){
 const char* plan_hash=std::getenv("BB_FEX_REPAIR_PLAN_SHA256");
 const char* directory_hash=std::getenv("BB_FEX_REPAIR_DIRECTORY_SHA256");
 const char* requests_hash=std::getenv("BB_FEX_REPAIR_REQUEST_SHA256");
 if(!plan_hash||!directory_hash||!requests_hash||plan.parent_path()!=output)return {};
 try{
  constexpr size_t MaxRequestBytes=4096,MaxCatalogBytes=16u<<20;
  struct Pin{std::string name;size_t limit;FileStamp stamp;};
  std::vector<Pin> pins;
  auto read=[&](std::string name,size_t limit){
   auto file=files.Open(name,limit);const auto stamp=file.OpenedStamp();
   auto bytes=file.ReadRange(0,stamp.value.st_size,stamp);
   pins.push_back({std::move(name),limit,stamp});return bytes;
  };
  auto stable=[&](const Pin& pin){
   FileStamp named{};
   Require(!lstat((output/pin.name).c_str(),&named.value)&&named==pin.stamp&&
           files.Open(pin.name,pin.limit).OpenedStamp()==pin.stamp,"FEX repair input changed");
  };
  auto request_bytes=read("repair-requests.bin",MaxRequestBytes);
  Require(RepairDigest(request_bytes)==requests_hash,"FEX repair request identity");
  const auto repairs=RepairRequests(request_bytes);
  Require(!repairs.empty()&&repairs.size()<=16,"FEX repair-only shard budget");
  const auto requested=[&]{
   const auto bytes=read(plan.filename().string(),MaxPlanBytes);
   Require(RepairDigest(bytes)==plan_hash,"FEX repair plan identity");
   return PlanCount(bytes); // The exact previously completed plan has already passed Plan.
  }();
  const auto key=BbCpuCache::Key(identity);
  const auto directory=[&]{
   const auto bytes=read("directory.bin",MaxDirectoryBytes);
   Require(RepairDigest(bytes)==directory_hash,"FEX repair directory identity");
   return Decode(bytes,key,image);
  }();
  Require(directory.shards.size()<=shard_limit,"FEX repair shard limit");
  const BbCacheValidation::Policy policy{image,sections,GIT_HASH};
  std::set<uint64_t> verified_pages;
  struct CatalogRepair{std::string name;std::vector<std::byte> bytes;std::optional<Pin> prior;};
  std::vector<CatalogRepair> catalogs;size_t staged_bytes=0;
  std::set<Digest> selected_catalogs;
  for(auto id:repairs){
   Require(id<directory.shards.size(),"FEX repair shard index");
   const auto& meta=directory.shards[id];
   auto file=read(Filename(meta.seeds),BbCpuCache::PrefixBytes+BbCpuCache::MaxPayload);
   Require(file.size()==meta.file_bytes&&BbCpuCache::Hash(file)==meta.hash,"FEX repair shard checksum");
   auto checked=BbCacheValidation::Validate(BbCpuCache::Check(file,identity),policy);
   Require(checked&&checked->code_bytes==meta.code_bytes,"FEX repair FXCC validation");
   for(const auto& block:checked->blocks)for(auto guest:block.pages){
    if(!verified_pages.insert(guest).second)continue;
    auto page=std::lower_bound(directory.pages.begin(),directory.pages.end(),guest,
                              [](const auto& entry,uint64_t offset){return entry.guest<offset;});
    Require(page!=directory.pages.end()&&page->guest==guest&&page->bytes==std::min<uint64_t>(4096,image-guest)&&
            BbCpuCache::Hash({reinterpret_cast<const std::byte*>(base+guest),size_t(page->bytes)})==page->hash,
            "FEX repair source page proof");
   }
   // A legacy directory with no separate catalog retains that exact format.
   if(!meta.catalog_bytes)continue;
   Require(selected_catalogs.insert(meta.catalog_hash).second,"FEX repair duplicate catalog");
   auto proof=MakeCatalog(file,*checked);
   std::vector<std::byte> bytes;
   if(meta.catalog_root_bytes){
    auto paged=EncodePagedCatalog(proof,meta,key,image,GIT_HASH);
    Require(paged.root_bytes==meta.catalog_root_bytes&&paged.hash==meta.catalog_hash,"FEX repair paged catalog identity");
    bytes=std::move(paged.bytes);
   }else{
    bytes=EncodeCatalog(proof,meta,key,image,GIT_HASH);
    Require(BbCpuCache::Hash(bytes)==meta.catalog_hash,"FEX repair flat catalog identity");
   }
   Require(bytes.size()==meta.catalog_bytes,"FEX repair catalog size");
   const auto name=CatalogFilename(meta.catalog_hash);const auto path=output/name;
   struct stat st{};const bool present=!lstat(path.c_str(),&st);
   Require(present||errno==ENOENT,"FEX repair catalog state");
   std::optional<Pin> prior;
   if(present){
    if(read(name,MaxCatalogBytes)==bytes)continue;
    prior=std::move(pins.back());pins.pop_back();
   }
   Require(bytes.size()<=(32u<<20)-staged_bytes,"FEX repair catalog budget");
   staged_bytes+=bytes.size();catalogs.push_back({name,std::move(bytes),std::move(prior)});
  }
  for(const auto& pin:pins)stable(pin);
  for(const auto& catalog:catalogs){
   const auto path=output/catalog.name;
   if(catalog.prior){stable(*catalog.prior);Preserve(path);}
   Publish(path,catalog.bytes);
   Require(read(catalog.name,MaxCatalogBytes)==catalog.bytes,"FEX repaired catalog changed");
  }
  // The coordinator acknowledges the same still-named request snapshot. Any
  // later append remains observable and is never removed by this shortcut.
  if(!catalogs.empty())for(const auto& pin:pins)stable(pin);
  std::printf("{\"event\":\"done\",\"backend\":\"fex\",\"preparation_policy\":3,\"repair_only\":true,"
              "\"repair_request_sha256\":\"%s\",\"repaired_shards\":%zu,\"catalogs_rebuilt\":%zu,"
              "\"repair_validated_source_pages\":%zu,\"requested\":%llu,"
              "\"compiled\":0,\"compiled_shards\":0,\"reused_shards\":%zu,\"cached_entries\":%zu,"
              "\"shards\":%zu,\"guest_executed\":false}\n",
              requests_hash,repairs.size(),catalogs.size(),verified_pages.size(),(unsigned long long)requested,
              directory.shards.size(),directory.entries.size(),directory.shards.size());
  return directory.entries.size();
 }catch(const std::exception& error){
  std::fprintf(stderr,"FEX PREPARE repair-only unavailable: %s; original preparation retained\n",error.what());
  return {};
 }
}
// Only the producer may extend an existing directory. A hint never selects
// guest bytes or authorizes execution. Validate both plans and rederive the
// small, strictly additive difference. Keep all published shard IDs stable.
struct Extension {
 std::string base_plan,base_index;
 FileStamp directory_stamp,plan_stamp,old_plan_stamp;
 std::vector<uint64_t> added;
};
inline std::optional<Extension> CheckExtension(OwnedDirectory& files,const fs::path& plan,
 const fs::path& output,const Directory& previous,std::span<const uint64_t> requested,size_t limit){
 const char* old=std::getenv("BB_FEX_EXTEND_BASE_PLAN");
 const char* index=std::getenv("BB_FEX_EXTEND_BASE_INDEX");
 if(!old||!index||plan.parent_path()!=output||previous.entries.empty()||
    previous.shards.size()>limit||std::getenv("BB_FEX_REPAIR_REQUEST_SHA256"))return {};
 try{
  Extension e{old,index};
  if(e.base_plan.size()!=64||e.base_plan.find_first_not_of("0123456789abcdef")!=std::string::npos||
     e.base_index.size()!=64||fs::exists(output/"repair-requests.bin"))return {};
  auto read=[&](std::string name,size_t max,FileStamp& stamp){
   auto file=files.Open(name,max);stamp=file.OpenedStamp();
   return file.ReadRange(0,stamp.value.st_size,stamp);
  };
  const auto prior=[&]{
   const auto raw=read("plan-"+e.base_plan+".bin",MaxPlanBytes,e.old_plan_stamp);
   Require(RepairDigest(raw)==e.base_plan,"FEX extension prior plan");
   return Plan(raw,previous.image_bytes);
  }();
  if(requested.size()<=prior.size()||requested.size()-prior.size()>64)return {};
  size_t at=0;
  for(auto value:requested){
   if(at<prior.size()&&prior[at]==value)++at;
   else if(at<prior.size()&&prior[at]<value)return {};
   else e.added.push_back(value);
  }
  if(at!=prior.size())return {};
  {
   const auto raw=read(plan.filename().string(),MaxPlanBytes,e.plan_stamp);
   Require(plan.filename()=="plan-"+RepairDigest(raw)+".bin"&&PlanCount(raw)==requested.size()&&
           !memcmp(raw.data()+16,requested.data(),requested.size_bytes()),"FEX extension current plan");
  }
  const auto bytes=read("directory.bin",MaxDirectoryBytes,e.directory_stamp);
  // Same exact bytes as the typed directory independently decoded above.
  Require(RepairDigest(bytes)==e.base_index&&bytes==Encode(previous),"FEX extension base directory");
  return e;
 }catch(const std::exception&){return {};}
}
inline void PublishExtension(OwnedDirectory& files,const fs::path& output,const fs::path& plan,
 const Extension& extension,const Directory& result){
 const auto next=output/("directory.bin.previous-delta-"+std::to_string(getpid())+"-"+extension.base_index);
 Publish(next,Encode(result));
 Require(files.Open("directory.bin",MaxDirectoryBytes).OpenedStamp()==extension.directory_stamp&&
         files.Open(plan.filename().string(),MaxPlanBytes).OpenedStamp()==extension.plan_stamp&&
         files.Open("plan-"+extension.base_plan+".bin",MaxPlanBytes).OpenedStamp()==extension.old_plan_stamp&&
         !fs::exists(output/"repair-requests.bin"),"FEX extension input changed before publication");
 Require(renamex_np(next.c_str(),(output/"directory.bin").c_str(),RENAME_SWAP|RENAME_NOFOLLOW_ANY)==0,
         "FEX atomic directory extension");
}
inline uint64_t Generate(FEXCore::Context::ContextImpl& ctx,FEXCore::Core::InternalThreadState* thread,
 const fs::path& plan,const fs::path& output,const BbCpuCache::Identity& identity,
 std::span<const std::pair<uint64_t,uint64_t>> sections,uintptr_t base,uint64_t image,
 const FEXCore::ExecutableFileInfo& source,size_t shard_limit=MaxShards){
 Require(ctx.GetCodeCache().EnableCodeCaching()&&ctx.LatestOffset==0,"FEX offline context must collect relocations before any execution");
 OwnedDirectory admitted_output(output); // Caller binds the selected QA/formal role; retain ownership/no-link validation.
 if(auto repaired=RepairOnly(admitted_output,plan,output,identity,sections,base,image,shard_limit))return *repaired;
 const auto requested=Plan(Read(plan,MaxPlanBytes),image);Directory result{image,BbCpuCache::Key(identity)};
 std::optional<Directory> previous;try{previous=Decode(Read(output/"directory.bin",96u<<20),result.key,image);}catch(const std::exception&){}
 std::set<size_t> repairs;
 if(fs::exists(output/"repair-requests.bin"))repairs=RepairRequests(Read(output/"repair-requests.bin",65536));
 const auto extension=previous&&repairs.empty()?CheckExtension(admitted_output,plan,output,*previous,requested,shard_limit):std::nullopt;
 // The extension proof binds the exact prior table and both plans. Never
 // fall through to an unbounded full build on a failed maintenance proof.
 if(std::getenv("BB_FEX_EXTEND_BASE_PLAN")&&
    previous&&previous->shards.size()+128>=shard_limit&&!extension)
  throw std::runtime_error("FEX maintenance requires current extension proof");
 std::vector<uint64_t> group;
 bool compacting=false;
 const auto& entries=extension?extension->added:requested;
 const auto carried=extension?previous->shards.size():0;
 if(extension)result.shards=previous->shards;
 const auto covered=[&](uint64_t guest){
  if(!extension)return false;
  const auto& prior=previous->entries;
  const auto it=std::lower_bound(prior.begin(),prior.end(),guest,[](const Entry& e,uint64_t value){return e.guest<value;});
  return it!=prior.end()&&it->guest==guest;
 };
 std::map<Digest,size_t> completed;std::map<size_t,std::vector<uint64_t>> old_entries;
 if(previous&&!extension){for(size_t id=0;id<previous->shards.size();++id)if(!repairs.contains(id))completed.emplace(previous->shards[id].seeds,id);for(auto e:previous->entries)old_entries[e.shard].push_back(e.guest);}
 ctx.GetCodeCache().InitiateCacheGeneration();
 std::map<uint64_t,Page> used_pages;std::map<uint64_t,uint64_t> published;
 if(previous)for(auto page:previous->pages)used_pages.emplace(page.guest,page);
 uint64_t compiled=0,reused=carried,rejected=0,batches=0,splits=0,deferred=0,unavailable=0,redundant=0;bool stored=false;
 constexpr size_t Batch=64;
 const auto end_of_batch=[&](size_t begin){const auto page_end=(entries[begin]|uint64_t(4095))+1;return std::min(begin+Batch,size_t(std::lower_bound(entries.begin()+begin,entries.end(),page_end)-entries.begin()));};
 size_t roots=0;for(size_t begin=0;begin<entries.size();begin=end_of_batch(begin))++roots;
 Require(shard_limit<=MaxShards&&carried<=shard_limit,"FEX requested batch budget");
 const auto partition_path=output/"batch-partitions.bin";Partitions::Rows previous_parts,next_parts;std::vector<std::byte> partition_bytes;
 if(!extension)try{partition_bytes=Read(partition_path,Partitions::MaxBytes);previous_parts=Partitions::Decode(partition_bytes,result.key);}catch(const std::exception&){}
 const auto attempt=[&](size_t begin,size_t end,size_t reserved=MaxShards){
  const auto& entries=compacting?group:(extension?extension->added:requested);
  stored=false;
  const size_t id=reserved==MaxShards?result.shards.size():reserved;
  const auto store=[&](const Shard& meta){
   if(reserved==MaxShards)result.shards.push_back(meta);
   else{Require(reserved<result.shards.size(),"FEX reserved root slot");result.shards[reserved]=meta;}
   stored=true;
  };
  const auto seeds=BbCpuCache::Hash(std::as_bytes(std::span(entries).subspan(begin,end-begin)));
  if(extension&&!compacting){
   if(std::all_of(entries.begin()+begin,entries.begin()+end,covered))return true;
   Require(std::none_of(previous->shards.begin(),previous->shards.end(),[&](const Shard& s){return s.seeds==seeds;}),
           "FEX extension cannot replace a published shard");
  }
  if(auto done=completed.find(seeds);done!=completed.end()){
   auto meta=previous->shards[done->second];struct stat st{};
   // A completed directory binds the real compiler/source identity and shard
   // checksum. Carry its proof forward; runtime still hashes/validates payloads
   // at use. Do not read every unchanged ARM payload for incremental captures.
   if(meta.file_bytes&&(!lstat((output/Filename(seeds)).c_str(),&st)&&S_ISREG(st.st_mode)&&st.st_uid==getuid()&&uint64_t(st.st_size)==meta.file_bytes)){
    if(std::all_of(old_entries[done->second].begin(),old_entries[done->second].end(),[&](auto guest){return published.contains(guest);})){++reused;++redundant;return true;}
    EnsureCatalog(output,meta,identity,sections,image);
    store(meta);for(auto guest:old_entries[done->second])published.try_emplace(guest,id);++reused;
    return true;
   }
  }
  // Stable requested batches are independent checkpoints. A missing/corrupt
  // payload is rebuilt; completed valid shards survive interruption unchanged.
  const auto path=output/Filename(seeds);std::vector<std::byte> file;std::optional<BbCacheValidation::Validated> checked;
  try{
   auto seed=Read(fs::path(path.string()+".seed"),64);Require(seed.size()==64&&!memcmp(seed.data(),result.key.data(),32)&&!memcmp(seed.data()+32,seeds.data(),32),"FEX saved seed batch differs");
   file=Read(path,BbCpuCache::PrefixBytes+(16u<<20));
   auto payload=BbCpuCache::Check(file,identity);checked=BbCacheValidation::Validate(payload,{image,sections,GIT_HASH});Require(bool(checked),"FEX old shard invalid");
   ++reused;
  }catch(const std::exception&){file.clear();checked.reset();}
  if(!checked){
   auto buffer=ctx.GetLatest();
   for(size_t i=begin;i<end;++i){
    const auto address=base+entries[i];auto owned=ctx.SyscallHandler->LookupExecutableFileSection(thread,address);
    if(!owned||!ctx.CheckIfBlockIsCacheable(*thread,address,FEXCore::Config::Get_MAXINST()())){++rejected;continue;}
    FEXCore::Allocator::ScopedJITWriteProtect write;
    const auto old=ctx.LatestOffset;ctx.CompileRIP(thread,address);Require(ctx.GetLatest()==buffer,"FEX offline shard overflow");compiled+=ctx.LatestOffset!=old;
   }
   if(!thread->LookupCache->Shared->BlockList.empty()){
    const auto raw_path=output/("payload-"+std::to_string(getpid())+".tmp");int fd=open(raw_path.c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);Require(fd>=0,"FEX raw output");
    bool saved;{FEXCore::Allocator::ScopedJITWriteProtect write;saved=ctx.GetCodeCache().SaveData(*thread,fd,{source,base,base,base+image},0);}
    const bool durable=saved&&fsync(fd)==0;close(fd);Require(durable,"FEX serializer failed");
    auto payload=Read(raw_path,16u<<20);checked=BbCacheValidation::Validate(payload,{image,sections,GIT_HASH});
    if(checked){auto prefix=BbCpuCache::Prefix(payload,identity);file.assign(prefix.begin(),prefix.end());file.insert(file.end(),payload.begin(),payload.end());}
    else{std::fprintf(stderr,"FEX PREPARE batch=%zu unavailable: original FXCC validation refused; own JIT retained\n",begin/Batch);rejected+=end-begin;}
    unlink(raw_path.c_str());
   }
   // Preparation owns this unpublished buffer: no guest/thread can execute it.
   // Keep its original size, clear links through the existing implementation.
   {FEXCore::Allocator::ScopedJITWriteProtect write;auto lock=thread->LookupCache->AcquireWriteLock();thread->LookupCache->ClearCache(lock);ctx.LatestOffset=0;thread->CPUBackend->ClearRelocations();}
   if(checked){
    if(fs::exists(path))Preserve(path);
    Publish(path,file);auto seed_path=fs::path(path.string()+".seed");
    if(fs::exists(seed_path))Preserve(seed_path);
    std::vector<std::byte> record(64);memcpy(record.data(),result.key.data(),32);memcpy(record.data()+32,seeds.data(),32);Publish(seed_path,record);++batches;
   }
  }
  if(!checked)return false;
  if(compacting){
   // Only merge complete same-page groups. Never import incidental
   // compiler routes or change the prior set of guest source pages.
   for(auto guest:group){
    auto block=std::find_if(checked->blocks.begin(),checked->blocks.end(),
                            [&](const auto& b){return b.guest==guest;});
    if(block==checked->blocks.end())return false;
    for(auto addr:block->pages){
     auto page=used_pages.find(addr);
     if(page==used_pages.end()||!BbCacheValidation::Inside({image,sections,GIT_HASH},addr)||
        page->second.bytes!=std::min<uint64_t>(4096,image-addr)||
        page->second.hash!=BbCpuCache::Hash({reinterpret_cast<const std::byte*>(base+addr),size_t(page->second.bytes)}))return false;
    }
   }
   Shard meta{file.size(),checked->code_bytes,BbCpuCache::Hash(file),seeds};
   EnsureCatalog(output,meta,identity,sections,image,file,&*checked);
   store(meta);return true;
  }
  if(std::all_of(checked->blocks.begin(),checked->blocks.end(),[&](const auto& block){return covered(block.guest)||published.contains(block.guest);})){++redundant;return true;}
  Shard meta{file.size(),checked->code_bytes,BbCpuCache::Hash(file),seeds};EnsureCatalog(output,meta,identity,sections,image,file,&*checked);store(meta);
  for(auto& b:checked->blocks){if(covered(b.guest))continue;published.try_emplace(b.guest,id);for(auto page:b.pages)if(!used_pages.contains(page)){
   Require(page<image&&BbCacheValidation::Inside({image,sections,GIT_HASH},page),"FEX cached source page unavailable");const auto n=std::min<uint64_t>(4096,image-page);
   used_pages.emplace(page,Page{page,n,BbCpuCache::Hash({reinterpret_cast<const std::byte*>(base+page),size_t(n)})});
  }}
  return true;
 };
 size_t reclaimed=0;
 if(extension&&shard_limit-carried<=128){
  // Bound maintenance independently of the number of guest routes. Prefer
  // dense groups so a single pass normally leaves room for the next delta.
  std::vector<unsigned> counts(carried);
  for(auto e:previous->entries)++counts.at(e.shard);
  std::map<unsigned,std::vector<Entry>> candidates;
  for(auto e:previous->entries)if(counts[e.shard]==1)candidates[e.guest>>12].push_back(e);
  std::vector<const std::vector<Entry>*> ordered;
  for(auto& [_,rows]:candidates)if(rows.size()>=2&&rows.size()<=Batch)ordered.push_back(&rows);
  std::stable_sort(ordered.begin(),ordered.end(),[](auto a,auto b){return a->size()>b->size();});
  std::set<Digest> used;
  for(auto& sh:previous->shards)used.insert(sh.seeds);
  std::vector<size_t> target(carried);
  for(size_t i=0;i<carried;++i)target[i]=i;
  size_t work=0;
  compacting=true;
  for(const auto* rows:ordered){
   if(work+rows->size()>256)break;
   group.clear();
   for(auto e:*rows)group.push_back(e.guest);
   if(!used.insert(BbCpuCache::Hash(std::as_bytes(std::span(group)))).second)continue;
   work+=group.size();
   const auto keep=rows->front().shard;
   if(!attempt(0,group.size(),keep))continue;
   for(auto e:*rows)target[e.shard]=keep;
   reclaimed+=rows->size()-1;
  }
  compacting=false;
  if(reclaimed){
   std::vector<size_t> slots(carried,MaxShards);
   size_t count=0;
   for(size_t i=0;i<carried;++i)if(target[i]==i){
    slots[i]=count;result.shards[count++]=result.shards[i];
   }
   Require(count+reclaimed==carried,"FEX compact slot count");
   result.shards.resize(count);
   for(auto& e:previous->entries){
    const auto slot=slots[target[e.shard]];
    Require(slot<count,"FEX compact route");e.shard=uint32_t(slot);
   }
   reused=carried-reclaimed;
  }
  if(entries.size()>shard_limit-result.shards.size()){
   std::printf(R"({"event":"capacity-pending","backend":"fex","guest_executed":false})" "\n");
   return previous->entries.size();
  }
 }
 Require(roots+result.shards.size()<=shard_limit,"FEX requested batch budget");
 size_t extra=shard_limit-roots-result.shards.size();
 for(size_t begin=0;begin<entries.size();){
  const auto end=end_of_batch(begin);const auto seed=BbCpuCache::Hash(std::as_bytes(std::span(entries).subspan(begin,end-begin)));
  auto old=previous_parts.find(seed);const bool partitioned=old!=previous_parts.end()&&Partitions::Count(old->second)==end-begin;
  if(partitioned||!attempt(begin,end)){
   // Preserve later batches' original reservations. The first successful child
   // uses this root's slot; an empty marker is never needed by the runtime.
   const size_t reserved=result.shards.size();bool unused=true;
   result.shards.push_back({0,0,{},seed});std::vector<uint8_t> parts;
   const auto recover=[&](auto&& self,size_t lo,size_t hi)->void{
    const auto n=hi-lo;
    if(!unused&&!extra){parts.push_back(uint8_t(n));deferred+=n;return;}
    if(attempt(lo,hi,unused?reserved:MaxShards)){
     if(stored){if(unused)unused=false;else --extra;}
     parts.push_back(uint8_t(n));return;
    }
    if(n==1){parts.push_back(129);++unavailable;return;}
    ++splits;const auto mid=lo+n/2;self(self,lo,mid);self(self,mid,hi);
   };
   if(partitioned){
    size_t at=begin;for(auto part:old->second){const auto n=part&127;if(part&128){parts.push_back(part);++unavailable;}else recover(recover,at,at+n);at+=n;}
   }else if(end-begin==1){parts.push_back(129);++unavailable;}
   else{++splits;const auto mid=begin+(end-begin)/2;recover(recover,begin,mid);recover(recover,mid,end);}
   if(unused){Require(result.shards.size()==reserved+1,"FEX empty root reservation");result.shards.pop_back();++extra;}
   next_parts.emplace(seed,std::move(parts));
  }else if(!stored)++extra;
  std::printf("{\"event\":\"compile-progress\",\"done\":%zu,\"total\":%zu,\"active\":1,\"capacity\":1,\"backend\":\"fex\"}\n",end,entries.size());std::fflush(stdout);begin=end;
 }
 Require(result.shards.size()<=shard_limit,"FEX published shard budget");
 for(auto& [_,page]:used_pages)result.pages.push_back(page);
 if(extension){
  // Linear merge, without building a map of millions of old addresses.
  const auto& old=previous->entries;
  result.entries.reserve(old.size()+published.size());
  auto at=old.begin();
  for(auto [guest,shard]:published){
   while(at!=old.end()&&at->guest<guest)result.entries.push_back(*at++);
   result.entries.push_back({guest,shard});
  }
  result.entries.insert(result.entries.end(),at,old.end());
  if(reclaimed){
   const auto checked=Decode(Encode(result),result.key,image);
   auto cur=checked.entries.begin();
   for(const auto& prior:old){
    while(cur!=checked.entries.end()&&cur->guest<prior.guest)++cur;
    Require(cur!=checked.entries.end()&&cur->guest==prior.guest&&cur->shard==prior.shard,"FEX lost compact route");
   }
   std::printf("FEX maintenance reclaimed=%zu preserved=%zu\n",reclaimed,old.size());
  }
  PublishExtension(admitted_output,output,plan,*extension,result);
 }else{
  for(auto [guest,shard]:published)result.entries.push_back({guest,shard});
  if(fs::exists(output/"directory.bin"))Preserve(output/"directory.bin");
  Publish(output/"directory.bin",Encode(result));
 }
 // Do not create a scheduling file on an entirely successful preparation, or
 // rewrite unchanged partitions on incremental runs. An interrupted/corrupt
 // sidecar merely repeats original compilation and validation recovery.
 if(!extension&&(!next_parts.empty()||!partition_bytes.empty())){
  const auto bytes=Partitions::Encode(next_parts,result.key);
  if(bytes!=partition_bytes){if(fs::exists(partition_path))Preserve(partition_path);Publish(partition_path,bytes);}
 }
 std::printf("{\"event\":\"done\",\"backend\":\"fex\",\"preparation_policy\":3,\"requested\":%zu,\"extension_only\":%s,\"added_entries\":%zu,\"base_plan_sha256\":\"%s\",\"base_index_sha256\":\"%s\",\"compiled\":%llu,\"rejected\":%llu,\"reused_shards\":%llu,\"compiled_shards\":%llu,\"cached_entries\":%zu,\"shards\":%zu,\"fallback_splits\":%llu,\"unavailable_entries\":%llu,\"fallback_budget_deferred\":%llu,\"redundant_shards\":%llu,\"guest_executed\":false}\n",requested.size(),extension?"true":"false",extension?entries.size():0,extension?extension->base_plan.c_str():"",extension?extension->base_index.c_str():"",(unsigned long long)compiled,(unsigned long long)rejected,(unsigned long long)reused,(unsigned long long)batches,result.entries.size(),result.shards.size(),(unsigned long long)splits,(unsigned long long)unavailable,(unsigned long long)deferred,(unsigned long long)redundant);
 return result.entries.size();
}
}
