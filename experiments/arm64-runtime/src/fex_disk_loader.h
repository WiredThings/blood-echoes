// SPDX-License-Identifier: MIT
#pragma once
#include "fex_disk_service.h"
#include "fex_disk_io.h"
#include "fex_entry_pages.h"
#include "bb_stutter_audit.h"
#include "bb_cpu_cache_validation.h"
#include "fex_compiled_units.h"
#include "fex_verified_shard.h"
#include "fex_paged_catalog.h"
#include "git_version.h"
#include "Interface/Context/Context.h"
#include "Interface/Core/LookupCache.h"
#include <FEXCore/Debug/InternalThreadState.h>
#include <FEXCore/Utils/AllocatorHooks.h>
#include <FEXCore/HLE/SyscallHandler.h>
#include <mutex>
#include <array>
#include <atomic>
#include <set>
#include <chrono>
#include <cstdio>
#include <cstdlib>
// Retained in the actual consumer binary. Storage compatibility is separate
// from both the original machine-code identity and producer scheduling policy.
extern "C" __attribute__((used)) inline const unsigned char bb_fex_storage_schema_1=1;
namespace BbFexDisk {
// Explicit QA observation only. Off: no trace allocation, file, logging or
// extra cache lock. It is not a product/proof authority and changes no budget.
class ProofAccessTrace {
 int fd=-1;const size_t maximum;size_t sequence{};
 std::mutex mutex;std::atomic<bool> active{true};
 static bool Write(int descriptor,const char* bytes,size_t count){
  size_t done=0;while(done<count){const auto n=write(descriptor,bytes+done,count-done);if(n<0&&errno==EINTR)continue;if(n<=0)return false;done+=size_t(n);}return true;
 }
 static bool SameNode(const struct stat& a,const struct stat& b){return a.st_dev==b.st_dev&&a.st_ino==b.st_ino;}
 static void Directory(int descriptor,bool private_mode){struct stat st{};Require(!fstat(descriptor,&st)&&S_ISDIR(st.st_mode)&&st.st_uid==getuid()&&!(st.st_mode&0022)&&(!private_mode||(st.st_mode&0777)==0700),"FEX QA trace owned directory");}
 ProofAccessTrace(int descriptor,size_t budget,size_t limit):fd(descriptor),maximum(limit){
  char header[160];const auto n=std::snprintf(header,sizeof(header),"FEX_PROOF_TRACE1\tbudget=%zu\tmax_records=%zu\n",budget,maximum);
  if(n<=0||size_t(n)>=sizeof(header)||!Write(fd,header,size_t(n))){fd=-1;throw std::runtime_error("FEX QA trace header write");}
 }
 void Finish(const char* reason){
  if(fd<0)return;char footer[128];const auto n=std::snprintf(footer,sizeof(footer),"END\trecords=%zu\treason=%s\n",sequence,reason);
  if(n>0&&size_t(n)<sizeof(footer))(void)Write(fd,footer,size_t(n));(void)fsync(fd);close(fd);fd=-1;active=false;
 }
 void Record(char operation,size_t key,size_t retained,int hit,ShardProofs& cache){
  if(fd<0)return;const auto churn=cache.Churn();const auto group=key>>32?(key>>32)-1:key;const auto part=key>>32?key&0xffffffffu:0;
  char line[256];const auto n=std::snprintf(line,sizeof(line),"%zu\t%c\t%zu\t%c\t%zu\t%zu\t%d\t%zu\t%zu\t%zu\t%zu\n",++sequence,operation,group,key>>32?'U':'R',part,retained,hit,cache.Bytes(),churn[0],churn[1],churn[2]);
  if(n<=0||size_t(n)>=sizeof(line)||!Write(fd,line,size_t(n))){Finish("write-error");return;}
  if(sequence==maximum)Finish("cap");
 }
public:
 static constexpr size_t MaxRecords=131072;
 static std::unique_ptr<ProofAccessTrace> Open(const fs::path& data,const std::string& name,size_t budget,size_t limit=MaxRecords){
  Require(limit&&limit<=MaxRecords,"FEX QA trace cap");
  Require(name.starts_with("fex-disk-qa-trace-")&&name.ends_with(".tsv")&&name.size()<=96&&name.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")==std::string::npos&&name.find("..") == std::string::npos,"FEX QA trace basename");
  Require(data.is_absolute()&&data==data.lexically_normal()&&fs::canonical(data)==data,"FEX QA trace canonical data root");
  struct Descriptor {int value=-1;~Descriptor(){if(value>=0)close(value);}} parent{open(data.c_str(),O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC)};
  Require(parent.value>=0,"FEX QA trace data open");Directory(parent.value,false);
  Descriptor work{openat(parent.value,"arm64-runtime-work",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC)};
  Require(work.value>=0,"FEX QA trace work open");Directory(work.value,true);
  struct stat data_open{},data_named{},work_open{},work_named{};
  Require(!fstat(parent.value,&data_open)&&!lstat(data.c_str(),&data_named)&&SameNode(data_open,data_named)&&!fstat(work.value,&work_open)&&!fstatat(parent.value,"arm64-runtime-work",&work_named,AT_SYMLINK_NOFOLLOW)&&SameNode(work_open,work_named),"FEX QA trace parent replaced");
  Descriptor target{openat(work.value,name.c_str(),O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600)};
  Require(target.value>=0,"FEX QA trace exclusive new file");struct stat opened{},named{};
  Require(!fstat(target.value,&opened)&&S_ISREG(opened.st_mode)&&opened.st_uid==getuid()&&opened.st_nlink==1&&(opened.st_mode&0777)==0600&&!fstatat(work.value,name.c_str(),&named,AT_SYMLINK_NOFOLLOW)&&SameNode(opened,named)&&!lstat(data.c_str(),&data_named)&&SameNode(data_open,data_named)&&!fstatat(parent.value,"arm64-runtime-work",&work_named,AT_SYMLINK_NOFOLLOW)&&SameNode(work_open,work_named),"FEX QA trace output replaced or linked");
  auto result=std::unique_ptr<ProofAccessTrace>(new ProofAccessTrace(target.value,budget,limit));target.value=-1;return result;
 }
 static std::unique_ptr<ProofAccessTrace> FromEnvironment(size_t budget){
  const auto name=getenv("BB_FEX_DISK_QA_TRACE");if(!name||!*name)return {};
  const auto data=getenv("BB_DATA_DIR");Require(data&&*data,"FEX QA trace data role required");
  const std::string prefix=name;Require(prefix.ends_with(".tsv"),"FEX QA trace basename extension");
  // Export/game/restart are distinct processes sharing one QA data role. Their
  // exclusive outputs cannot consume or overwrite another process's trace.
  const auto output=prefix.substr(0,prefix.size()-4)+"-"+std::to_string(getpid())+".tsv";
  auto result=Open(data,output,budget);std::printf("FEX DISK QA proof trace file=%s max_records=%zu; observation only\n",output.c_str(),MaxRecords);return result;
 }
 ~ProofAccessTrace(){std::scoped_lock lock{mutex};Finish("close");}
 bool Active()const{return active.load(std::memory_order_relaxed);}
 std::shared_ptr<const VerifiedShard> Find(ShardProofs& cache,size_t key,const FileStamp& stamp){
  if(!Active())return cache.Find(key,stamp);std::scoped_lock lock{mutex};auto result=cache.Find(key,stamp);Record('F',key,result?result->RetainedBytes():0,bool(result),cache);return result;
 }
 void Put(ShardProofs& cache,size_t key,std::shared_ptr<const VerifiedShard> proof){
  if(!Active()){cache.Put(key,std::move(proof));return;}std::scoped_lock lock{mutex};const auto retained=proof->RetainedBytes();cache.Put(key,std::move(proof));Record('P',key,retained,-1,cache);
 }
};
class Loader final : public PreparedDirectory {
 fs::path root;BbCpuCache::Identity identity;Directory index;RouteBuckets buckets;
 std::vector<std::pair<uint64_t,uint64_t>> sections;uintptr_t base;
 enum class ShardState : uint8_t { PreferPacked, PreferLoose, Rejected };
 std::mutex status_mutex,first_read_mutex;
 // Only small paged catalogs may run in parallel. Keep at most four small
 // reads in flight and serialize large or whole-file reads as before.
 std::array<std::mutex,4> small_catalog_gates;
 // Only concurrent failures enter this bounded set of recovery gates.
 // Healthy selected reads and JIT publication do not acquire these locks.
 std::array<std::mutex,64> recovery_gates;
 std::vector<ShardState> shard_states;
 std::unique_ptr<OwnedDirectory> files;std::unique_ptr<ShardProofs> proofs;size_t proof_budget{};
 std::unique_ptr<ProofAccessTrace> proof_trace;
 // Declared after files so the worker joins before its index is destroyed.
 std::optional<LooseLayout> loose_layout;
 std::unique_ptr<EntryLearner> learner;
 std::unique_ptr<EntryReadAhead> entry_pages;
 std::shared_ptr<const VerifiedShard> FindProof(size_t key,const FileStamp& stamp){return proof_trace?proof_trace->Find(*proofs,key,stamp):proofs->Find(key,stamp);}
 void PutProof(size_t key,std::shared_ptr<const VerifiedShard> proof){if(proof_trace)proof_trace->Put(*proofs,key,std::move(proof));else proofs->Put(key,std::move(proof));}
 std::atomic<uint64_t> container_fallbacks{},packed_attempt_failures{};
 std::atomic<uint64_t> hits{},misses{},rejected{},copied{},budget{};
 std::atomic<uint64_t> load_ns{},jit_count{},jit_ns{};
 std::atomic<uint64_t> whole_reads{},read_bytes{},hash_bytes{},proof_hits{},writer_wait_ns{},writer_hold_ns{},raced{},catalog_reads{},root_reads{},unit_metadata_reads{},metadata_bytes{},native_bytes{};
 ShardState Status(size_t shard){std::scoped_lock guard{status_mutex};return shard_states[shard];}
 void Prefer(size_t shard,ShardState previous,ShardState next){
  std::scoped_lock guard{status_mutex};
  if(shard_states[shard]==previous)shard_states[shard]=next;
 }
 void Reject(size_t shard,const char* reason){
  {
   std::scoped_lock guard{status_mutex};
   if(shard_states[shard]==ShardState::Rejected)return;
   shard_states[shard]=ShardState::Rejected;
  }
  ++rejected;
  std::fprintf(stderr,"FEX DISK rejected shard=%zu reason=%s; own JIT retained\n",shard,reason);
  // A bounded append requests local repair on the next normal preparation.
  int fd=open((root/"repair-requests.bin").c_str(),O_WRONLY|O_CREAT|O_APPEND|O_NOFOLLOW|O_CLOEXEC,0600);
  if(fd>=0){struct stat st{};if(!fstat(fd,&st)&&S_ISREG(st.st_mode)&&st.st_uid==getuid()&&st.st_size<65536){uint64_t n=shard;(void)write(fd,&n,8);}close(fd);}
 }
 struct Input {
  // At most one retained full payload exists. Hot range reads do not acquire
  // this gate; it is separate from every FEX JIT/lookup/invalidation lock.
  std::unique_lock<std::mutex> first_read;
  std::shared_ptr<const VerifiedShard> proof;std::vector<std::byte> bytes;size_t offset{},unit{};
 };
 Input PreparePaged(size_t shard,uint64_t guest,bool packed){
  static_assert(sizeof(size_t)>=8);
  const auto& meta=index.shards[shard];Input in;auto native=files->OpenPart(shard,false,Filename(meta.seeds),meta.file_bytes,BbCpuCache::PrefixBytes+(16u<<20),packed);auto stamp=native.OpenedStamp();Require(uint64_t(stamp.value.st_size)==meta.file_bytes,"FEX paged native size");
  auto snapshot=entry_pages&&(packed||loose_layout)?entry_pages->Snapshot():nullptr;
  const auto progress=hits.load(std::memory_order_relaxed);
  const bool learn=learner&&progress>=EntryLearner::Trigger&&progress<EntryLearner::Finish;
  size_t selected{},catalog_begin{},catalog_end{};std::shared_ptr<const VerifiedShard> unit;
  {
   // Paged unit proofs are private to this Load. The real ordered trace shows
   // essentially no unit-proof reuse before ordinary JIT mappings serve repeat
   // execution; retaining them adds shared LRU/accounting work.
   // The immutable index always picks the same stripe for both packed
   // and loose access to a shard. Keep lookup, decode and root publication
   // under that gate. ShardProofs separately serializes its shared LRU.
   auto& stripe=meta.catalog_bytes<=64u*1024
       ?small_catalog_gates[shard%small_catalog_gates.size()]:first_read_mutex;
   BbAudit::Scope waiting{92,shard,200000};
   std::scoped_lock gate{stripe};
   waiting.End();
   BbAudit::Scope metadata{94,shard,200000};
   auto routing=FindProof(shard,stamp);
   // OpenedStamp remains the same fresh pinned-descriptor observation across
   // gate waits and native ReadRange's final fence. Never rebase it here.
   auto catalog=files->OpenPart(shard,true,CatalogFilename(meta.catalog_hash),meta.catalog_bytes,16u<<20,packed);const auto observed=catalog.OpenedStamp();Require(uint64_t(observed.value.st_size)==meta.catalog_bytes,"FEX paged file size");
   const bool new_root=!routing;
   auto select=[&]{selected=routing->Select(guest);const auto& range=routing->catalog_ranges.at(selected);return std::pair{range.offset,range.bytes};};
   auto data=new_root?catalog.ReadSelectedRange(meta.catalog_root_bytes,observed,[&](std::span<const std::byte> prefix){
    read_bytes+=prefix.size();hash_bytes+=prefix.size();metadata_bytes+=prefix.size();++catalog_reads;++root_reads;auto root=DecodePagedRoot(prefix,meta,index.key,{index.image_bytes,sections,GIT_HASH});root->stamp=stamp;routing=std::move(root);return select();
   },snapshot.get()):[&]{const auto range=select();return catalog.ReadRange(range.first,range.second,observed,snapshot.get());}();
   read_bytes+=data.size();hash_bytes+=data.size();metadata_bytes+=data.size();++catalog_reads;++unit_metadata_reads;auto decoded=DecodePagedUnit(data,*routing,selected,meta,index.key,{index.image_bytes,sections,GIT_HASH});decoded->stamp=stamp;unit=std::move(decoded);
   // The root becomes shared only after the final catalog stamp AND original
   // root/unit hashes and structure checks succeed. The selected unit is NEVER
   // looked up/published in the shared cache; its native bytes are still read
   // and hashed below and its guest pages checked under the original JIT locks.
   if(packed&&stamp.physical_bytes&&observed.physical_bytes&&BbAudit::EnabledFor(97)){
    const auto& r=routing->catalog_ranges.at(selected);
    catalog_begin=observed.offset%EntryPages::PageSize+r.offset;
    catalog_end=catalog_begin+r.bytes;
   }
   if(learn&&(loose_layout||observed.physical_bytes))try{
    std::scoped_lock lock{learner->mutex};
    if(!learner->sealed){
     const auto& r=routing->catalog_ranges.at(selected);
     if(new_root)learner->Add(catalog.Slot(),observed,0,meta.catalog_root_bytes);
     learner->Add(catalog.Slot(),observed,r.offset,r.bytes);
    }
   }catch(...){}
   if(new_root)PutProof(shard,routing);
  }
  BbAudit::Scope native_io{96,shard,200000};
  Require(unit&&unit->units.size()==1&&unit->catalog_ranges.empty(),"FEX paged selected proof");in.proof=std::move(unit);const auto& u=in.proof->units[0];in.bytes=native.ReadRange(BbCpuCache::PrefixBytes+in.proof->metadata.code_offset+u.begin,u.end-u.begin,stamp,snapshot.get());read_bytes+=in.bytes.size();hash_bytes+=in.bytes.size();native_bytes+=in.bytes.size();Require(BbCpuCache::Hash(in.bytes)==in.proof->unit_hashes[0],"FEX paged native checksum");
  if(learn&&(loose_layout||stamp.physical_bytes))try{
   std::scoped_lock lock{learner->mutex};
   if(!learner->sealed)learner->Add(native.Slot(),stamp,BbCpuCache::PrefixBytes+in.proof->metadata.code_offset+u.begin,in.bytes.size());
  }catch(...){}
  // QA only, 16-bit logical shard and four 11-bit page numbers relative
  // to the first physical page of the catalog and native parts respectively.
  if(catalog_end&&BbAudit::EnabledFor(97)){
   const size_t start=stamp.offset%EntryPages::PageSize+BbCpuCache::PrefixBytes+in.proof->metadata.code_offset+u.begin;
   const size_t end=start+in.bytes.size();
   const auto pages=shard|((catalog_begin>>14)<<16)|(((catalog_end-1)>>14)<<27)|
                    ((start>>14)<<38)|(((end-1)>>14)<<49);
   static const bool spans=[]{
    const char* value=std::getenv("BB_FEX_QA_SPANS");
    return value&&std::string_view(value)=="1";
   }();
   if(!spans)BbAudit::Record(97,BbAudit::Now(),0,0,pages);
   else{
    // For a compact, unordered read set record 512-byte blocks relative
    // to each part's first physical page. Omit unrepresentable intervals.
    auto interval=[](size_t a,size_t b)->uint64_t{
     if(!b||a>=b||a/512>65535)return 0;
     const size_t n=(b-1)/512-a/512+1;
     return n<=255?(a/512)|(n<<16):0;
    };
    const auto directory=interval(catalog_begin,catalog_end),code=interval(start,end);
    if(directory&&code)BbAudit::Record(100,BbAudit::Now(),0,0,shard|(directory<<16)|(code<<40));
   }
  }
  return in;
 }
 Input Prepare(size_t shard,uint64_t guest,bool packed=true){
  if(index.shards[shard].catalog_root_bytes)return PreparePaged(shard,guest,packed);
  const auto& meta=index.shards[shard];Input in;auto file=files->OpenPart(shard,false,Filename(meta.seeds),meta.file_bytes,BbCpuCache::PrefixBytes+(16u<<20),packed);auto stamp=file.OpenedStamp();
  Require(uint64_t(stamp.value.st_size)==meta.file_bytes,"shard file size");in.proof=FindProof(shard,stamp);bool reused=bool(in.proof);
  if(!in.proof){
   // Preserve Acquire's fresh observation through the gate wait and final
   // range read, just like the paged path. Re-stamping here both repeats an
   // fstat and discards evidence of a write while waiting for another reader.
   in.first_read=std::unique_lock{first_read_mutex};in.proof=FindProof(shard,stamp);reused=bool(in.proof);
   if(!in.proof){
    if(meta.catalog_bytes){
     auto catalog=files->OpenPart(shard,true,CatalogFilename(meta.catalog_hash),meta.catalog_bytes,16u<<20,packed);Require(uint64_t(catalog.OpenedStamp().value.st_size)==meta.catalog_bytes,"FEX unit catalog file size");auto data=catalog.ReadRange(0,meta.catalog_bytes,catalog.OpenedStamp());read_bytes+=data.size();hash_bytes+=data.size();++catalog_reads;
     auto verified=DecodeCatalog(data,meta,index.key,{index.image_bytes,sections,GIT_HASH});verified->stamp=stamp;in.proof=std::move(verified);PutProof(shard,in.proof);std::vector<std::byte>{}.swap(data);
     in.first_read.unlock();
    }else{
    in.bytes=file.ReadRange(0,size_t(stamp.value.st_size),stamp);++whole_reads;read_bytes+=in.bytes.size();hash_bytes+=in.bytes.size();
    Require(BbCpuCache::Hash(in.bytes)==meta.hash,"shard checksum");
    auto raw=BbCpuCache::Check(in.bytes,identity);hash_bytes+=raw.size();auto checked=BbCacheValidation::Validate(raw,{index.image_bytes,sections,GIT_HASH});
    Require(checked&&checked->code_bytes==meta.code_bytes,"shard compatibility/structure");auto source=raw.subspan(checked->code_offset,checked->code_bytes);
    auto verified=std::make_shared<VerifiedShard>();verified->stamp=stamp;verified->units=CompiledUnits(source,*checked);verified->metadata=std::move(*checked);verified->unit_hashes.reserve(verified->units.size());
    for(const auto& u:verified->units){auto bytes=source.subspan(u.begin,u.end-u.begin);verified->unit_hashes.push_back(BbCpuCache::Hash(bytes));hash_bytes+=bytes.size();}
    in.proof=std::move(verified);in.unit=in.proof->Select(guest);in.offset=BbCpuCache::PrefixBytes+in.proof->metadata.code_offset+in.proof->units[in.unit].begin;
    PutProof(shard,in.proof);
    // Legacy v1 admission still checks the complete payload. Retain only the
    // selected unit before allowing another full read, never wait for FEX
    // publication while holding the full-payload gate or its allocation.
    const auto& u=in.proof->units[in.unit];std::vector<std::byte> selected(in.bytes.begin()+in.offset,in.bytes.begin()+in.offset+u.end-u.begin);
    std::vector<std::byte>{}.swap(in.bytes);in.bytes=std::move(selected);in.offset=0;in.first_read.unlock();return in;
    }
   }
   if(in.first_read.owns_lock())in.first_read.unlock();
  }
  if(reused)++proof_hits;in.unit=in.proof->Select(guest);const auto& u=in.proof->units[in.unit];
  in.bytes=file.ReadRange(BbCpuCache::PrefixBytes+in.proof->metadata.code_offset+u.begin,u.end-u.begin,stamp);read_bytes+=in.bytes.size();hash_bytes+=in.bytes.size();
  Require(BbCpuCache::Hash(in.bytes)==in.proof->unit_hashes[in.unit],"verified compiled unit checksum");return in;
 }
 Input PrepareWithFallback(size_t shard,uint64_t guest,ShardState preferred){
  const bool packed=preferred==ShardState::PreferPacked;
  try{return Prepare(shard,guest,packed);}catch(const std::exception&){
   const auto& meta=index.shards[shard];
   if(!files->HasPackedPart(shard,false,meta.file_bytes)&&
      !files->HasPackedPart(shard,true,meta.catalog_bytes))throw;
   if(packed)++packed_attempt_failures;
   std::scoped_lock gate{recovery_gates[shard%recovery_gates.size()]};
   const auto current=Status(shard);
   if(current==ShardState::Rejected)throw;
   try{
    // An in-flight request may have read the old route while another
    // recovered. Admit its own selected unit through the established route
    // without opening a second recovery attempt or publishing another choice.
    if(current!=preferred)return Prepare(shard,guest,current==ShardState::PreferPacked);
    if(packed)++container_fallbacks;
    auto recovered=Prepare(shard,guest,!packed);
    Prefer(shard,preferred,packed?ShardState::PreferLoose:ShardState::PreferPacked);
    return recovered;
   }catch(const std::exception& error){
    // Both routes failed this request. Reject before releasing the gate so
    // queued failures cannot start a duplicate probe or append another repair.
    Reject(shard,error.what());
    throw;
   }
  }
 }
public:
 static uint64_t Now(){return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
 void Report(){const auto f=files->Statistics();std::printf("FEX DISK file-handles opens=%llu reuses=%llu evictions=%llu invalidations=%llu retained=%llu proof_budget=%zu retention_budget=%zu\n",(unsigned long long)f[0],(unsigned long long)f[1],(unsigned long long)f[2],(unsigned long long)f[3],(unsigned long long)f[4],proof_budget,OwnedDirectory::RetentionBudget);std::printf("FEX DISK containers index_bytes=%zu fallbacks=%llu packed_attempt_failures=%llu\n",files->ContainerBytes(),(unsigned long long)container_fallbacks.load(),(unsigned long long)packed_attempt_failures.load());std::printf("FEX DISK totals hits=%llu misses=%llu rejected=%llu copied_bytes=%llu budget_fallbacks=%llu load_ms=%.3f fallback_compiles=%llu fallback_path_ms=%.3f whole_reads=%llu read_bytes=%llu hash_bytes=%llu proof_hits=%llu proof_bytes=%zu writer_wait_ms=%.3f writer_hold_ms=%.3f\n",(unsigned long long)hits.load(),(unsigned long long)misses.load(),(unsigned long long)rejected.load(),(unsigned long long)copied.load(),(unsigned long long)budget.load(),load_ns.load()/1e6,(unsigned long long)jit_count.load(),jit_ns.load()/1e6,(unsigned long long)whole_reads.load(),(unsigned long long)read_bytes.load(),(unsigned long long)hash_bytes.load(),(unsigned long long)proof_hits.load(),proofs->Bytes(),writer_wait_ns.load()/1e6,writer_hold_ns.load()/1e6);std::printf("FEX DISK unit-index catalog_reads=%llu root_reads=%llu unit_metadata_reads=%llu metadata_bytes=%llu native_bytes=%llu\n",(unsigned long long)catalog_reads.load(),(unsigned long long)root_reads.load(),(unsigned long long)unit_metadata_reads.load(),(unsigned long long)metadata_bytes.load(),(unsigned long long)native_bytes.load());const auto churn=proofs->Churn();std::printf("FEX DISK proof-cache evictions=%zu invalidations=%zu oversized=%zu raced_publications=%llu\n",churn[0],churn[1],churn[2],(unsigned long long)raced.load());}
 void EndCompilation(uint64_t start) override{jit_ns.fetch_add(Now()-start,std::memory_order_relaxed);if((jit_count.fetch_add(1,std::memory_order_relaxed)+1)%256==0)Report();}
 Loader(fs::path directory,const BbCpuCache::Identity& expected,std::span<const std::pair<uint64_t,uint64_t>> ranges,uintptr_t image,uint64_t bytes)
 :root(std::move(directory)),identity(expected),sections(ranges.begin(),ranges.end()),base(image){
  const auto initialization_start=Now();
  Require(root.is_absolute()&&fs::canonical(root)==root,"FEX prepared directory must be canonical");
  files=std::make_unique<OwnedDirectory>(root,true);
  auto directory_raw=Read(root/"directory.bin",96u<<20);index=Decode(directory_raw,BbCpuCache::Key(identity),bytes);buckets.Build(index);shard_states.resize(index.shards.size(),ShardState::PreferPacked);
  const auto directory_ready=Now();
  std::error_code container_error;
  if(fs::exists(root/"container-index.bin",container_error)||container_error)try{
   Digest digest{};memcpy(digest.data(),directory_raw.data()+directory_raw.size()-32,32);
   files->ConfigureContainers(Read(root/"container-index.bin",ContainerIndex::MaxBytes),index,digest);
  }catch(const std::exception& error){std::fprintf(stderr,"FEX DISK optional container index unavailable: %s; original files retained\n",error.what());}
  if(!files->Containers()){
   Digest digest{};memcpy(digest.data(),directory_raw.data()+directory_raw.size()-32,32);
   loose_layout.emplace(LooseLayout{index,digest});
  }
  std::vector<std::byte>{}.swap(directory_raw);
  entry_pages=EntryReadAhead::FromEnvironment(files->Containers());
  if(!std::getenv("BB_FEX_QA_ENTRY_PAGES")&&std::getenv("BB_FEX_CAPTURE_ROOT")){
   try{
    auto file=files->Open("entry-learned-v1.bin",EntryPages::MaxBytes);
    auto pin=file.OpenedStamp();auto bytes=file.ReadRange(0,pin.value.st_size,pin);
    Require(!memcmp(bytes.data(),"BFXHINT3",std::min<size_t>(8,bytes.size())),"FEX learned format");
    entry_pages=std::make_unique<EntryReadAhead>(loose_layout?
      EntryPages::Decode(bytes,*loose_layout):EntryPages::Decode(bytes,*files->Containers()));
   }catch(...){
    const auto* quick=std::getenv("BB_QUICKLOAD_PENDING");
    if(!quick||std::string_view(quick)!="1")learner=std::make_unique<EntryLearner>();
   }
  }
  proof_budget=ShardProofs::MaxBytes-(entry_pages?32u<<10:0)-OwnedDirectory::RetentionBudget-files->ContainerBytes();proofs=std::make_unique<ShardProofs>(proof_budget);
  try{proof_trace=ProofAccessTrace::FromEnvironment(proof_budget);}catch(const std::exception& error){std::fprintf(stderr,"FEX DISK optional QA proof trace unavailable: %s; original loading retained\n",error.what());}
  const auto routing_ready=Now();
  // Decode already admitted the complete directory's checksum, identity,
  // image bounds, sorted routes and page extents. Registered-code membership
  // belongs to the selected Load below, before any guest memory is read.
  std::printf("FEX DISK directory shards=%zu entries=%zu metadata_bytes=%zu; payloads deferred, original JIT budget unchanged\n",index.shards.size(),index.entries.size(),buckets.Bytes()+index.entries.size()*sizeof(Entry)+index.shards.size()*sizeof(Shard)+index.pages.size()*sizeof(Page));
  std::printf("FEX DISK initialization directory_ms=%.3f routing_ms=%.3f total_ms=%.3f selected_membership_deferred=1\n",(directory_ready-initialization_start)/1e6,(routing_ready-directory_ready)/1e6,(routing_ready-initialization_start)/1e6);
 }
 ~Loader() override{Report();}
 uint64_t ContainerFallbacks()const{return container_fallbacks.load(std::memory_order_relaxed);}
 uint64_t PackedAttemptFailures()const{return packed_attempt_failures.load(std::memory_order_relaxed);}
 uint64_t Hits()const override{return hits.load(std::memory_order_relaxed);}
 uint64_t CopiedBytes()const override{return copied.load(std::memory_order_relaxed);}
 uint64_t CatalogReads()const override{return catalog_reads.load(std::memory_order_relaxed);}
 uint64_t WholeReads()const override{return whole_reads.load(std::memory_order_relaxed);}
 uint64_t NativeBytes()const override{return native_bytes.load(std::memory_order_relaxed);}
 uint64_t ReadBytes()const override{return read_bytes.load(std::memory_order_relaxed);}
 size_t ProofBytes() override{return proofs->Bytes();}
 uintptr_t Load(FEXCore::Core::InternalThreadState* thread,uint64_t rip) override{
  if(rip<base)return 0;const auto offset=rip-base;if(offset>=index.image_bytes){++misses;return 0;}
  const auto* entry=buckets.Find(index,offset);
  if(!entry){++misses;return 0;}
  auto& ctx=*static_cast<FEXCore::Context::ContextImpl*>(thread->CTX);
  struct Timing{Loader& self;uint64_t start=Now();~Timing(){self.load_ns.fetch_add(Now()-start,std::memory_order_relaxed);}} timing{*this};
  const auto shard=entry->shard;
  const auto preferred=Status(shard);if(preferred==ShardState::Rejected)return 0;
  try{
   const BbCacheValidation::Policy policy{index.image_bytes,sections,GIT_HASH};
   Require(BbCacheValidation::Inside(policy,offset),"FEX directory entry outside registered code");
   auto input=PrepareWithFallback(shard,offset,preferred);const auto& checked=input.proof->metadata;const auto unit=input.proof->units[input.unit];const auto needed=unit.end-unit.begin;
   bool target=false;std::set<uint64_t> pages;
   for(auto& b:checked.blocks)if(b.host>=unit.begin&&b.host<unit.end){target|=b.guest==offset;pages.insert(b.pages.begin(),b.pages.end());}
   Require(target,"directory target absent from shard");
   std::vector<const Page*> source_pages;source_pages.reserve(pages.size());
   for(auto page:pages){auto p=std::lower_bound(index.pages.begin(),index.pages.end(),page,[](auto& p,uint64_t n){return p.guest<n;});
    Require(p!=index.pages.end()&&p->guest==page,"actual guest code page absent");
    // Directory Decode checked nonzero bytes <=4096 and image-end bounds.
    // Check BOTH registered-code endpoints before hashing guest memory. This
    // is needed even when the metadata only references a valid page start.
    Require(BbCacheValidation::Inside(policy,p->guest)&&BbCacheValidation::Inside(policy,p->guest+p->bytes-1),"FEX directory page outside registered code");
    source_pages.push_back(&*p);
   }
   std::vector<FEXCore::CPU::Relocation> relocations;
   for(auto r:checked.relocs)if(r.offset>=unit.begin&&r.offset<unit.end){
    auto out=FEXCore::CPU::Relocation::Default();out.Header.Offset=r.offset;out.Header.Type=FEXCore::CPU::RelocationTypes(r.kind);
    if(r.kind==0)out.NamedSymbolLiteral.Symbol=FEXCore::CPU::RelocNamedSymbolLiteral::NamedSymbol::SYMBOL_LITERAL_EXITFUNCTION_LINKER;
    else{out.GuestRIP.RegisterIndex=uint8_t(r.reg);out.GuestRIP.GuestRIP=r.rip;}relocations.push_back(out);
   }
   // I/O, checksums, complete FXCC parsing and relocation selection precede the
   // JIT write lock. Another compiler may have published/rotated meanwhile.
   bool installed=false;const auto result=[&]() -> uintptr_t {
   auto invalidation=FEXCore::GuardSignalDeferringSection<std::shared_lock>(ctx.GetCodeInvalidationMutex(),thread);
   const auto wait=Now();std::unique_lock writer{ctx.CodeBufferWriteMutex};writer_wait_ns+=Now()-wait;
   struct HoldTiming{Loader& self;uint64_t start=Now();bool active=true;void Finish(){if(active){self.writer_hold_ns+=Now()-start;active=false;}}~HoldTiming(){Finish();}} hold{*this};
   auto buffer=ctx.GetLatest();if(thread->LookupCache->Shared!=buffer->LookupCache.get())return 0;
   if(auto existing=thread->LookupCache->FindBlock(thread,rip))return existing;
   const auto start=(ctx.LatestOffset+15)&~size_t{15};
   if(start>buffer->UsableSize()||needed>buffer->UsableSize()-start){++budget;return 0;}
   if(Status(shard)==ShardState::Rejected)return 0;
   // This also prevents a precise invalidation from re-publishing an old block
   // after code changed. Source-page checks occur on a disk miss, never per draw.
   for(const auto* p:source_pages)
    Require(BbCpuCache::Hash({reinterpret_cast<const std::byte*>(base+p->guest),size_t(p->bytes)})==p->hash,"actual guest code page changed");
   auto destination=std::span{reinterpret_cast<std::byte*>(buffer->Ptr)+start,needed};
   {
    FEXCore::Allocator::ScopedJITWriteProtect write;
    std::memcpy(destination.data(),input.bytes.data()+input.offset,needed);
    Require(ctx.GetCodeCache().ApplyCodeRelocations(base,destination,relocations,uint32_t(unit.begin),false),"compiled-unit relocations");
    __builtin___clear_cache(reinterpret_cast<char*>(destination.data()),reinterpret_cast<char*>(destination.data()+destination.size()));
   }
   ctx.LatestOffset=start+destination.size();
   // Publish only after all bytes and relocations are ready. These entries use
   // the NORMAL buffer's lifetime, backpatching, delinking and invalidation.
   for(auto& b:checked.blocks)if(b.host>=unit.begin&&b.host<unit.end&&!thread->LookupCache->FindBlock(thread,base+b.guest)){
    fextl::vector<uint64_t> code_pages;for(auto p:b.pages)code_pages.push_back(base+p);
    thread->LookupCache->AddBlockMapping(thread,base+b.guest,code_pages,destination.data()+b.host-unit.begin);
    fextl::set<uint64_t> entries{base+b.guest};
    for(auto p:code_pages)if(thread->LookupCache->AddBlockExecutableRange(thread,entries,p,4096))ctx.SyscallHandler->MarkGuestExecutableRange(thread,p,4096);
   }
   const auto result=thread->LookupCache->FindBlock(thread,rip);Require(result!=0,"prepared target publication");
   installed=true;
   return result;
   }();
   if(!result)return 0;
   // Console writes and full-payload destruction stay outside BOTH FEX locks.
   std::vector<std::byte>{}.swap(input.bytes);if(input.first_read.owns_lock())input.first_read.unlock();
   if(!installed){++raced;return result;}
   const auto progress=++hits;copied+=needed;
   if(entry_pages){
    if(loose_layout)entry_pages->Observe(progress,root,*loose_layout);
    else entry_pages->Observe(progress,root,*files->Containers());
   }else if(learner&&progress==EntryLearner::Finish)try{
    {std::scoped_lock lock{learner->mutex};learner->sealed=true;}
    if(loose_layout)learner->Save(*files,*loose_layout);
    else learner->Save(*files,*files->Containers());
    learner->rows.clear();
   }catch(...){std::fprintf(stderr,"FEX optional learning skipped\n");}
   if(hits.load()<=8)std::printf("FEX DISK loaded shard=%zu unit_bytes=%zu shard_code_bytes=%zu; original compiled unit only, no IR/codegen\n",size_t(shard),needed,checked.code_bytes);
   if(progress%256==0){
    if(BbAudit::EnabledFor(98))BbAudit::Record(98,BbAudit::Now(),0,0,progress);
    Report();
   }
   return result;
  }catch(const std::exception& error){Reject(shard,error.what());return 0;}
 }
};
}
