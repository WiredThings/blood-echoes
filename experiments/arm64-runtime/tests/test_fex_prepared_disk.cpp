// Real FEX compiler/dispatcher/relocator and real existing HLE bridge. Authored
// x86 bytes only. Generation and consumption are separate macOS processes.
#include AETHER_ENGINE_SOURCE
#include "fex_disk_generate.h"
#include "fex_disk_loader.h"
#include "core/guest_cpu/fex_hle_bridge.h"
#include "cpu_cache_identity_inputs.h"
#include "bb_cpu_cache_build.h"
#include <FEXCore/HLE/SourcecodeResolver.h>
#include <cassert>
#include <thread>
using namespace Core::GuestCpu;
namespace fs=std::filesystem;
static unsigned calls;
static uint64_t sum(uint64_t a,uint64_t b){++calls;return a+b;}
struct Fixture{
 uintptr_t base,stack;size_t stack_bytes;FEXCore::ExecutableFileInfo file;
 std::array<std::pair<uint64_t,uint64_t>,2> sections{{{0,4096},{8192,12288}}};
 static bool Valid(void* ctx,uintptr_t a,size_t n,bool writable){auto& f=*static_cast<Fixture*>(ctx);return n&&((a>=f.stack&&a-f.stack<f.stack_bytes&&n<=f.stack_bytes-(a-f.stack))||(!writable&&a>=f.base&&a-f.base<32768&&n<=32768-(a-f.base)));}
 static std::optional<Core::GuestExecutionRange> Executable(void* ctx,uintptr_t at){auto& f=*static_cast<Fixture*>(ctx);if(at>=f.base&&at-f.base<32768)return Core::GuestExecutionRange{f.base,32768,true,false};return {};}
 static std::optional<FEXCore::ExecutableFileSectionInfo> Source(void* ctx,uintptr_t at){auto& f=*static_cast<Fixture*>(ctx);for(auto [lo,hi]:f.sections)if(at>=f.base+lo&&at<f.base+hi)return FEXCore::ExecutableFileSectionInfo{f.file,f.base,f.base+lo,f.base+hi};return {};}
};
static std::shared_ptr<BbFexDisk::VerifiedShard> SelectedCatalog(const fs::path& root,const BbFexDisk::Shard& meta,const BbFexDisk::Digest& key,const BbCacheValidation::Policy& policy,uint64_t guest){
 auto bytes=BbFexDisk::Read(root/BbFexDisk::CatalogFilename(meta.catalog_hash),16u<<20);
 if(!meta.catalog_root_bytes)return BbFexDisk::DecodeCatalog(bytes,meta,key,policy);
 auto proof=BbFexDisk::DecodePagedRoot(std::span(bytes).first(meta.catalog_root_bytes),meta,key,policy);const auto i=proof->Select(guest);const auto& range=proof->catalog_ranges[i];return BbFexDisk::DecodePagedUnit(std::span(bytes).subspan(range.offset,range.bytes),*proof,i,meta,key,policy);
}
static void TraceControls(const fs::path& root){
 assert(!fs::exists(root));assert(fs::create_directory(root));assert(!chmod(root.c_str(),0700));
 const auto work=root/"arm64-runtime-work";assert(fs::create_directory(work));assert(!chmod(work.c_str(),0700));
 const auto prior_trace=getenv("BB_FEX_DISK_QA_TRACE"),prior_data=getenv("BB_DATA_DIR");const bool had_trace=prior_trace,had_data=prior_data;
 const std::string old_trace=prior_trace?prior_trace:"",old_data=prior_data?prior_data:"";
 unsetenv("BB_FEX_DISK_QA_TRACE");setenv("BB_DATA_DIR","/missing/off-must-not-touch-data",1);
 assert(!BbFexDisk::ProofAccessTrace::FromEnvironment(65536)&&fs::is_empty(work));
 auto reject=[](auto operation){bool caught=false;try{operation();}catch(const std::exception&){caught=true;}assert(caught);};
 reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"../escape.tsv",65536);});
 reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-cap.tsv",65536,0);});
 reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-cap.tsv",65536,BbFexDisk::ProofAccessTrace::MaxRecords+1);});
 const std::array<std::byte,1> sentinel{std::byte{42}};BbFexDisk::Publish(work/"fex-disk-qa-trace-existing.tsv",sentinel);
 reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-existing.tsv",65536);});assert(BbFexDisk::Read(work/"fex-disk-qa-trace-existing.tsv",64)==std::vector<std::byte>(sentinel.begin(),sentinel.end()));
 fs::create_symlink(work/"fex-disk-qa-trace-existing.tsv",work/"fex-disk-qa-trace-linked.tsv");
 reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-linked.tsv",65536);});assert(fs::is_symlink(work/"fex-disk-qa-trace-linked.tsv"));
 fs::rename(work,root/"work-original");fs::create_symlink(root/"work-original",work);
 reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-parent.tsv",65536);});fs::remove(work);fs::rename(root/"work-original",work);
 assert(!chmod(work.c_str(),0755));reject([&]{BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-private.tsv",65536);});assert(!chmod(work.c_str(),0700));
 BbFexDisk::ShardProofs cache(65536);auto root_proof=std::make_shared<BbFexDisk::VerifiedShard>();auto unit_proof=std::make_shared<BbFexDisk::VerifiedShard>();
 root_proof->catalog_routes.reserve(3);unit_proof->metadata.blocks.reserve(2);
 auto trace=BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-cap.tsv",65536,8);
 trace->Put(cache,17,root_proof);assert(trace->Find(cache,17,{})==root_proof);
 const auto unit=(size_t{18}<<32)|3;trace->Put(cache,unit,unit_proof);assert(trace->Find(cache,unit,{})==unit_proof);assert(!trace->Find(cache,unit+1,{}));
 auto changed=unit_proof->stamp;changed.value.st_size=1;assert(!trace->Find(cache,unit,changed));
 auto replacement=std::make_shared<BbFexDisk::VerifiedShard>();replacement->stamp=changed;trace->Put(cache,17,replacement);assert(!trace->Find(cache,unit,changed));
 assert(!trace->Active());const auto capped_size=fs::file_size(work/"fex-disk-qa-trace-cap.tsv");
 for(unsigned i=0;i<16;++i){trace->Put(cache,17,replacement);assert(trace->Find(cache,17,changed));}
 assert(fs::file_size(work/"fex-disk-qa-trace-cap.tsv")==capped_size);trace.reset();
 const auto capped_raw=BbFexDisk::Read(work/"fex-disk-qa-trace-cap.tsv",16384);const std::string capped(reinterpret_cast<const char*>(capped_raw.data()),capped_raw.size());
 assert(capped.starts_with("FEX_PROOF_TRACE1\tbudget=65536\tmax_records=8\n1\tP\t17\tR\t0\t"));assert(capped.find("3\tP\t17\tU\t3\t")!=std::string::npos);assert(capped.ends_with("END\trecords=8\treason=cap\n"));
 {auto closing=BbFexDisk::ProofAccessTrace::Open(root,"fex-disk-qa-trace-close.tsv",65536);assert(closing->Find(cache,17,changed));}
 const auto close_raw=BbFexDisk::Read(work/"fex-disk-qa-trace-close.tsv",16384);const std::string closed(reinterpret_cast<const char*>(close_raw.data()),close_raw.size());assert(closed.ends_with("END\trecords=1\treason=close\n"));
 struct stat st{};assert(!lstat((work/"fex-disk-qa-trace-cap.tsv").c_str(),&st)&&(st.st_mode&0777)==0600&&st.st_nlink==1&&st.st_uid==getuid());
 setenv("BB_DATA_DIR",root.c_str(),1);setenv("BB_FEX_DISK_QA_TRACE","fex-disk-qa-trace-env.tsv",1);
 {auto from_environment=BbFexDisk::ProofAccessTrace::FromEnvironment(65536);assert(from_environment&&from_environment->Active());}
 const auto environment_path=work/("fex-disk-qa-trace-env-"+std::to_string(getpid())+".tsv");assert(fs::is_regular_file(environment_path));
 reject([&]{BbFexDisk::ProofAccessTrace::FromEnvironment(65536);}); // same PID never overwrites
 if(had_trace)setenv("BB_FEX_DISK_QA_TRACE",old_trace.c_str(),1);else unsetenv("BB_FEX_DISK_QA_TRACE");
 if(had_data)setenv("BB_DATA_DIR",old_data.c_str(),1);else unsetenv("BB_DATA_DIR");
 std::puts("FEX_PREPARED trace-off-zero-files=1 exclusive-owned-output=1 linked-target-refused=1 actual-root-unit-ordered=1 cap-footer=1 close-footer=1 after-cap-loading-preserved=1");
}
int main(int argc,char**argv){
 setvbuf(stdout,nullptr,_IONBF,0);assert(argc==4||argc==5);const bool actual_build=argc==5;if(actual_build)assert(std::string_view(argv[4])=="actual-build-identity");const std::string mode=argv[1];const bool generate=mode.starts_with("repair-only-")||mode=="extend"||mode=="generate"||mode=="generate-legacy"||mode=="generate-flat"||mode=="upgrade"||mode=="upgrade-metadata-only"||mode.starts_with("generate-isolated"),load=mode=="load"||mode=="load-legacy"||mode=="load-flat"||mode=="load-isolated"||mode=="load-paged-root-only";const bool isolated=mode.find("isolated")!=std::string::npos;
 fs::path root=argv[2];auto address=uintptr_t(std::strtoull(argv[3],nullptr,0));
 if(mode=="trace-control"){TraceControls(root);return 0;}
 auto acquired=AetherPS4::Fex::FexConfigLease::Acquire();assert(!std::holds_alternative<AetherPS4::Fex::EngineFailure>(acquired));
 FEXCore::Config::Set(FEXCore::Config::CONFIG_ENABLECODECACHINGWIP,generate?"1":"0");FEXCore::Config::Set(FEXCore::Config::CONFIG_ENABLELAZYCODECACHINGWIP,"0");FEXCore::Config::Set(FEXCore::Config::CONFIG_ENABLECODECACHEVALIDATION,"0");
 auto ctx=FEXCore::Context::Context::CreateNewContext(FEX::FetchHostFeatures());assert(ctx);
 void* memory=mmap(reinterpret_cast<void*>(address),32768,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANON,-1,0);if(memory==MAP_FAILED||uintptr_t(memory)!=address)std::fprintf(stderr,"authored mapping requested=%p actual=%p errno=%d\n",reinterpret_cast<void*>(address),memory,errno);assert(memory!=MAP_FAILED&&uintptr_t(memory)==address);
 AetherPS4::Fex::Mapping stack(16384,PROT_READ|PROT_WRITE);assert(stack.IsValid());
 Fixture f{address,uintptr_t(stack.Get()),16384};f.file.FileId=0x1234;f.file.Filename="authored-fex-prepared-blocks";
 HleCallRegistry registry;auto operation=registry.Register(MakeHleCallAdapter(sum),"prepared.sum");
 HleGuestBridge bridge(registry,Fixture::Valid,&f,nullptr,nullptr,Fixture::Executable,&f,Fixture::Source,&f);
 AetherPS4::Fex::BridgeSignalDelegator signals(0);auto handler=fextl::make_unique<AetherPS4::Fex::BridgeSyscallHandler>(bridge);
 ctx->SetSyscallHandler(handler.get());ctx->SetSignalDelegator(&signals);ctx->EnableExitOnHLT();assert(ctx->InitCore());
 auto* impl=static_cast<FEXCore::Context::ContextImpl*>(ctx.get());
 auto* code=static_cast<unsigned char*>(memory);memset(code,0xf4,32768);
 std::vector<unsigned char> first{0xbf,7,0,0,0,0xbe,5,0,0,0,0x48,0xb8};uint64_t op=operation->Operation();auto size=first.size();first.resize(size+8);memcpy(first.data()+size,&op,8);first.insert(first.end(),{0x0f,0x05});const size_t resume=first.size();first.insert(first.end(),{0x48,0x83,0xc0,10,0xf4});memcpy(code,first.data(),first.size());
 const unsigned char second[]={0x48,0x8d,0x05,25,0,0,0,0x8b,0,0xf4};memcpy(code+8192,second,sizeof(second));uint32_t data=57;memcpy(code+8192+32,&data,4);
 // This target is intentionally absent from the prepared catalogue. Cached
 // source block +600 jumps to it, exercising ordinary live direct backpatches.
 const unsigned char source[]={0xe9,0xfb,0x5f,0,0};memcpy(code+0x600,source,sizeof(source));const unsigned char target[]={0xb8,85,0,0,0,0xf4};memcpy(code+0x6600,target,sizeof(target));
 const unsigned char prepared_source[]={0xe9,0xfb,0xfe,0xff,0xff};memcpy(code+0x700,prepared_source,sizeof(prepared_source)); // independently moved unit -> another cached unit in SAME shard
 // A statically plausible candidate branches below the registered image. Its
 // genuine compiler output is rejected by the unchanged guest-RIP policy.
 if(isolated){code[0x100]=0xe9;const int32_t displacement=-0x1000-0x105;memcpy(code+0x101,&displacement,4);}
 if(mode=="generate-isolated-reclaimed"){
  code[0x2200]=0xe9;const int32_t displacement=-0x1000-0x2205;memcpy(code+0x1201,&displacement,4);
  const unsigned char good[]={0xb8,57,0,0,0,0xf4};memcpy(code+0x2100,good,sizeof(good));memcpy(code+0x2300,good,sizeof(good));
 }
 BbCpuCache::Identity identity;identity.runtime_build=CacheFixture::Text("actual-FEX-fixture-v1");identity.patched_code=BbCpuCache::Hash({reinterpret_cast<const std::byte*>(code),32768});identity.module_set=CacheFixture::Text("authored-main");identity.bridge_abi=CacheFixture::Text("prepared.sum/u64/u64/u64/"+std::to_string(op));identity.host_features=CacheFixture::Features(impl->HostFeatures);identity.codegen_config=CacheFixture::ContextConfig(*impl);if(actual_build){identity.runtime_build=BbCacheBuild::Runtime;identity.bridge_abi=CacheFixture::RegistryABI(BbCacheBuild::Bridge,registry,sizeof(HleCallFrame),alignof(HleCallFrame));}
 assert(BbCpuCache::Valid(identity));
 if(actual_build)std::printf("FEX_BUILD_IDENTITY actual-compiler-and-registry=1\n");
 if(mode=="reject-build"){
  assert(actual_build);bool refused=false;
  try{auto directory=BbFexDisk::OpenDirectory(root.string(),identity,f.sections,address,32768);}
  catch(const std::exception&){refused=true;}
  assert(refused);std::puts("FEX_BUILD_IDENTITY incompatible-build-refused=1");return 0;
 }
 const uint64_t rsp=f.stack+f.stack_bytes-16;auto*t=ctx->CreateThread(address,rsp);assert(t);
 AetherPS4::Fex::CallRetStack returns;assert(returns.IsReserved()&&!std::holds_alternative<AetherPS4::Fex::EngineFailure>(returns.MakeWritable()));returns.Initialize(t);AetherPS4::Fex::GuestSegmentState segments;segments.Initialize(t->CurrentFrame->State);
 std::vector<Core::GuestExecutionRange> ranges{{address,32768,true,false},{f.stack,f.stack_bytes,false,true}};assert(!std::holds_alternative<AetherPS4::Fex::EngineFailure>(handler->RegisterThread(t,ranges)));
 if(mode=="extend"){
  using namespace BbFexDisk;
  const auto prior=Read(root/"plan.bin",4096);
  const auto old_bytes=Read(root/"directory.bin",MaxDirectoryBytes);
  const auto old=Decode(old_bytes,BbCpuCache::Key(identity),32768);
  const auto old_hash=RepairDigest(prior),index_hash=RepairDigest(old_bytes);
  Publish(root/("plan-"+old_hash+".bin"),prior);
  auto seeds=Plan(prior,32768);
  seeds.push_back(0x2100);
  auto raw=prior;raw.resize(16+8*seeds.size());uint64_t count=seeds.size();
  memcpy(raw.data()+8,&count,8);memcpy(raw.data()+16,seeds.data(),8*count);
  const auto path=root/("plan-"+RepairDigest(raw)+".bin");Publish(path,raw);
  auto set=[](const char* name,const std::string& value){assert(!setenv(name,value.c_str(),1));};
  set("BB_FEX_EXTEND_BASE_PLAN",old_hash);set("BB_FEX_EXTEND_BASE_INDEX",index_hash);
  OwnedDirectory files(root);
  auto proof=[&]{return CheckExtension(files,path,root,old,seeds,MaxShards);};
  assert(proof()&&proof()->added==std::vector<uint64_t>{0x2100});
  assert(CheckExtension(files,path,root,old,seeds,old.shards.size()));
  assert(!CheckExtension(files,root/"plan.bin",root,old,seeds,MaxShards));
  auto removed=seeds;removed[0]=1;
  assert(!CheckExtension(files,path,root,old,removed,MaxShards));
  for(const auto name:{"BB_FEX_EXTEND_BASE_PLAN","BB_FEX_EXTEND_BASE_INDEX"}){
   std::string saved=getenv(name);set(name,std::string(64,'0'));assert(!proof());set(name,saved);
  }
  Publish(root/"repair-requests.bin",std::array<std::byte,8>{});assert(!proof());fs::remove(root/"repair-requests.bin");
  const auto held=root/"probe-held";
  const auto neighbor=root/Filename(old.shards.front().seeds);
  fs::rename(neighbor,held); // Extension must not enumerate or regenerate an unrelated old shard.
  auto n=Generate(*impl,t,path,root,identity,f.sections,address,32768,f.file);
  assert(!fs::exists(neighbor));fs::rename(held,neighbor);
  const auto d=Decode(Read(root/"directory.bin",MaxDirectoryBytes),BbCpuCache::Key(identity),32768);
  assert(n>old.entries.size()&&d.shards.size()==old.shards.size()+1&&calls==0);
  for(const auto& e:old.entries)assert(std::any_of(d.entries.begin(),d.entries.end(),[&](auto item){return item.guest==e.guest&&item.shard==e.shard;}));
  assert(std::any_of(d.entries.begin(),d.entries.end(),[&](auto item){return item.guest==0x2100&&item.shard==old.shards.size();}));
  assert(!proof());
  assert(Read(root/("directory.bin.previous-delta-"+std::to_string(getpid())+"-"+index_hash),MaxDirectoryBytes)==old_bytes);
  std::puts("FEX extension preserved all prior routes and atomic rollback");return 0;
 }
 if(mode.starts_with("repair-only-")){
  using namespace BbFexDisk;
  const auto index_path=root/"directory.bin",plan=root/"plan.bin",request=root/"repair-requests.bin";
  const auto index_bytes=Read(index_path,MaxDirectoryBytes);
  const auto index=Decode(index_bytes,BbCpuCache::Key(identity),32768);
  assert(index.shards.size()>=2);const auto& selected=index.shards[0];const auto& neighbor=index.shards[1];
  const bool paged=mode=="repair-only-controls";
  assert(bool(selected.catalog_root_bytes)==paged&&bool(neighbor.catalog_root_bytes)==paged);
  const auto selected_name=Filename(selected.seeds),catalog_name=CatalogFilename(selected.catalog_hash);
  const auto native_path=root/selected_name,catalog_path=root/catalog_name,neighbor_path=root/Filename(neighbor.seeds);
  const auto old_catalog=Read(catalog_path,16u<<20);
  const auto native_bytes=Read(native_path,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes);
  const auto neighbor_bytes=Read(neighbor_path,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes);
  OwnedDirectory files(root);
  const auto original_index=files.Open("directory.bin",MaxDirectoryBytes).OpenedStamp();
  const auto original_native=files.Open(selected_name,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes).OpenedStamp();
  const std::array<std::byte,8> selected_request{};
  Publish(request,selected_request);
  auto set=[&](const char* name,std::span<const std::byte> bytes){assert(!setenv(name,RepairDigest(bytes).c_str(),1));};
  set("BB_FEX_REPAIR_DIRECTORY_SHA256",index_bytes);
  set("BB_FEX_REPAIR_PLAN_SHA256",Read(plan,MaxPlanBytes));
  set("BB_FEX_REPAIR_REQUEST_SHA256",selected_request);
  auto repair=[&]{return RepairOnly(files,plan,root,identity,f.sections,address,32768,MaxShards);};
  auto replace=[&](const fs::path& path,std::span<const std::byte> bytes){Preserve(path);Publish(path,bytes);};
  auto corrupt=[&](const fs::path& path,size_t at,std::byte original){
   int fd=open(path.c_str(),O_WRONLY|O_NOFOLLOW|O_CLOEXEC);assert(fd>=0);const auto b=original^std::byte{1};
   assert(pwrite(fd,&b,1,at)==1&&!fsync(fd)&&!close(fd));
  };
  assert(repair()==index.entries.size());
  fs::rename(neighbor_path,neighbor_path.string()+".held");
  fs::remove(catalog_path);assert(repair()==index.entries.size());assert(Read(catalog_path,16u<<20)==old_catalog);
  corrupt(catalog_path,old_catalog.size()-1,old_catalog.back());assert(repair()==index.entries.size());
  assert(Read(catalog_path,16u<<20)==old_catalog);assert(!fs::exists(neighbor_path));
  fs::rename(neighbor_path.string()+".held",neighbor_path);
  assert(files.Open("directory.bin",MaxDirectoryBytes).OpenedStamp()==original_index);
  assert(files.Open(selected_name,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes).OpenedStamp()==original_native);
  assert(Read(neighbor_path,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes)==neighbor_bytes);
  assert(Read(request,4096)==std::vector<std::byte>(selected_request.begin(),selected_request.end()));
  for(const auto env:{"BB_FEX_REPAIR_PLAN_SHA256","BB_FEX_REPAIR_DIRECTORY_SHA256","BB_FEX_REPAIR_REQUEST_SHA256"}){
   const std::string old=getenv(env);assert(!setenv(env,std::string(64,'0').c_str(),1));assert(!repair());
   assert(!setenv(env,old.c_str(),1));
  }
  code[0]^=1;assert(!repair());code[0]^=1;
  std::array<std::byte,16> another{};another[8]=std::byte{1};replace(request,another);
  assert(!repair());set("BB_FEX_REPAIR_REQUEST_SHA256",another);assert(repair()==index.entries.size());
  std::vector<std::byte> oversized(4104);replace(request,oversized);
  set("BB_FEX_REPAIR_REQUEST_SHA256",oversized);assert(!repair());
  replace(request,selected_request);set("BB_FEX_REPAIR_REQUEST_SHA256",selected_request);
  corrupt(native_path,native_bytes.size()-1,native_bytes.back());assert(!repair());
  auto restored=Generate(*impl,t,plan,root,identity,f.sections,address,32768,f.file);
  assert(restored==index.entries.size());
  assert(Read(native_path,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes)==native_bytes);
  assert(Read(neighbor_path,BbCpuCache::MaxPayload+BbCpuCache::PrefixBytes)==neighbor_bytes);
  std::puts("FEX_REPAIR_ONLY controls passed: stable directory/request; untouched missing neighbor; exact missing/corrupt catalog reconstruction; invalid pins, source page and oversized request refused; native corruption original compile recovered");
  return 0;
 }
 if(generate){
  std::vector<uint64_t> seeds{0,resume,0x600,0x700,8192};if(isolated)seeds.insert(seeds.begin()+2,0x100);if(mode=="generate-isolated-reclaimed")seeds={0x100,0x2100,0x2200,0x2300};std::vector<std::byte> plan(16+seeds.size()*8);memcpy(plan.data(),"BFXPLAN1",8);uint64_t count=seeds.size();memcpy(plan.data()+8,&count,8);memcpy(plan.data()+16,seeds.data(),seeds.size()*8);
  if(fs::exists(root/"plan.bin"))assert(BbFexDisk::Read(root/"plan.bin",4096)==plan);else BbFexDisk::Publish(root/"plan.bin",plan);
  std::map<fs::path,BbCpuCache::Digest> prior;for(auto& p:fs::directory_iterator(root))if(p.path().extension()==".becc"&&mode!="upgrade-metadata-only")prior.emplace(p.path(),BbCpuCache::Hash(BbFexDisk::Read(p.path(),BbCpuCache::MaxPayload+4096)));
  if(mode=="generate-isolated-old-empty"&&!fs::exists(root/"directory.bin")){
   BbFexDisk::Directory old{32768,BbCpuCache::Key(identity)};
   old.shards.push_back({0,0,{},BbCpuCache::Hash(std::as_bytes(std::span(seeds).first(seeds.size()-1)))});
   old.shards.push_back({0,0,{},BbCpuCache::Hash(std::as_bytes(std::span(seeds).last(1)))});
   BbFexDisk::Publish(root/"directory.bin",BbFexDisk::Encode(old));
  }
  const size_t limit=mode=="generate-isolated-budget"||mode=="generate-isolated-reclaimed"?2:mode=="generate-isolated-tight"?3:BbFexDisk::MaxShards;
  auto compiled=isolated?BbFexDisk::Generate(*impl,t,root/"plan.bin",root,identity,f.sections,address,32768,f.file,limit):BbFexDisk::GenerateDirectory(*impl,t,(root/"plan.bin").string(),root.string(),identity,f.sections,address,32768,f.file);assert(compiled&&calls==0&&impl->LatestOffset==0);
  if(isolated){
   auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);std::set<uint64_t> present;for(auto e:d.entries)present.insert(e.guest);
   assert(!present.contains(0x100));
   for(auto shard:d.shards)assert(shard.file_bytes&&shard.code_bytes);
   if(mode=="generate-isolated-reclaimed")assert(present.contains(0x2100)&&present.contains(0x2300)&&!present.contains(0x2200)&&d.shards.size()<=2);
   else if(mode=="generate-isolated-budget")assert(d.shards.size()<=2&&present.contains(0)&&present.contains(8192));
   else for(auto n:seeds)if(n!=0x100)assert(present.contains(n));
   if(mode=="generate-isolated-tight")assert(d.shards.size()<=3);
  }
  for(const auto& [p,hash]:prior)assert(BbCpuCache::Hash(BbFexDisk::Read(p,BbCpuCache::MaxPayload+4096))==hash);
  if(mode=="generate-legacy"||mode=="generate-flat"){
   auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   if(mode=="generate-flat")for(auto& meta:d.shards){auto file=BbFexDisk::Read(root/BbFexDisk::Filename(meta.seeds),BbCpuCache::MaxPayload+4096);auto checked=BbCacheValidation::Validate(std::span(file).subspan(4096),{32768,f.sections,GIT_HASH});assert(checked);auto proof=BbFexDisk::MakeCatalog(file,*checked);auto data=BbFexDisk::EncodeCatalog(proof,meta,d.key,32768,GIT_HASH);meta.catalog_bytes=data.size();meta.catalog_root_bytes=0;meta.catalog_hash=BbCpuCache::Hash(data);BbFexDisk::Publish(root/BbFexDisk::CatalogFilename(meta.catalog_hash),data);}
   auto raw=BbFexDisk::Encode(d);const auto stride=mode=="generate-flat"?120:80;std::vector<std::byte> old(raw.begin(),raw.begin()+72);old[7]=std::byte(mode=="generate-flat"?'2':'1');
   for(size_t i=0;i<d.shards.size();++i)old.insert(old.end(),raw.begin()+72+128*i,raw.begin()+72+128*i+stride);
   old.insert(old.end(),raw.begin()+72+128*d.shards.size(),raw.end()-32);auto sum=BbCpuCache::Hash(old);auto bytes=std::as_bytes(std::span(sum));old.insert(old.end(),bytes.begin(),bytes.end());BbFexDisk::Preserve(root/"directory.bin");BbFexDisk::Publish(root/"directory.bin",old);
  }
  std::printf("FEX_PREPARED authored generated entries=%llu guest_executed=0\n",(unsigned long long)compiled);
 }else{
  if(mode=="reject-key")identity.bridge_abi[0]^=1;
  if(mode=="load-deferred-entry"||mode=="load-deferred-unused-entry"||mode=="load-deferred-unused-page"){
   auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   if(mode=="load-deferred-unused-page"){
    // Image-valid but outside registered code; this page is never selected.
    d.pages.push_back({4096,4096,{}});std::sort(d.pages.begin(),d.pages.end(),[](auto a,auto b){return a.guest<b.guest;});
   }else{
    // The directory's sorted/image/identity checks still hold. Only selecting
    // this fabricated route may refuse its shard, not merely opening it.
    d.entries.push_back({4096,d.entries.front().shard});std::sort(d.entries.begin(),d.entries.end(),[](auto a,auto b){return a.guest<b.guest;});
   }
   BbFexDisk::Preserve(root/"directory.bin");BbFexDisk::Publish(root/"directory.bin",BbFexDisk::Encode(d));
  }
  if(mode=="load-deferred-page-tail")f.sections[1].second=8193;
  if(mode=="load-bad-catalog"||mode=="load-missing-catalog"||mode=="load-other-metadata-corrupt"){
   auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);const auto name=root/BbFexDisk::CatalogFilename(d.shards.front().catalog_hash);
   if(mode=="load-other-metadata-corrupt"){
    auto bytes=BbFexDisk::Read(name,16u<<20);const auto& meta=d.shards.front();auto root_proof=BbFexDisk::DecodePagedRoot(std::span(bytes).first(meta.catalog_root_bytes),meta,d.key,{32768,f.sections,GIT_HASH});const auto target=root_proof->Select(0x600);assert(target!=root_proof->Select(0));const auto at=root_proof->catalog_ranges[target].offset;const int fd=open(name.c_str(),O_RDWR|O_NOFOLLOW);assert(fd>=0);unsigned char byte=0;assert(pwrite(fd,&byte,1,at)==1&&!fsync(fd));close(fd);
   }else if(mode=="load-missing-catalog")fs::rename(name,fs::path(name.string()+".preserved-for-test"));
   else{const int fd=open(name.c_str(),O_RDWR|O_NOFOLLOW|O_CLOEXEC);assert(fd>=0);unsigned char value=0;assert(pwrite(fd,&value,1,0)==1&&!fsync(fd));close(fd);}
  }
  bool admitted=true;try{handler->PreparedDisk=BbFexDisk::OpenDirectory(root.string(),identity,f.sections,address,32768);}catch(const std::exception&){admitted=false;}
  if(mode=="reject-key"||mode=="reject-index")assert(!admitted);
  else assert(admitted);
  assert(impl->LatestOffset==0&&t->LookupCache->FindBlock(t,address)==0); // no eager payload copy
  if(mode=="load-deferred-entry"){
   const auto before=handler->PreparedDisk->ReadBytes();
   assert(!handler->PreparedDisk->Load(t,address+4096));
   assert(handler->PreparedDisk->ReadBytes()==before&&handler->PreparedDisk->CopiedBytes()==0);
   assert(fs::exists(root/"repair-requests.bin"));
  }
  if(mode=="load-deferred-page-tail"){
   assert(!handler->PreparedDisk->Load(t,address+8192));
   assert(handler->PreparedDisk->CopiedBytes()==0&&!t->LookupCache->FindBlock(t,address+8192));
   assert(fs::exists(root/"repair-requests.bin"));
  }
  if(load){
   // Descriptor-bound range reads retain the original ownership/no-link rules
   // and detect writes between admission and consumption.
   const auto name="range-io-"+std::to_string(getpid())+".bin";const auto link=name+".link";std::array<std::byte,8> bytes{};BbFexDisk::Publish(root/name,bytes);BbFexDisk::OwnedDirectory dir(root);
   auto reject=[](auto operation){bool caught=false;try{operation();}catch(const std::exception&){caught=true;}assert(caught);};
   reject([&]{dir.Open("../escape",16);});fs::create_symlink(root/name,root/link);reject([&]{dir.Open(link,16);});fs::remove(root/link);
   fs::create_hard_link(root/name,root/link);reject([&]{dir.Open(name,16);});fs::remove(root/link);
   {auto file=dir.Open(name,16);auto old=file.OpenedStamp();const int fd=open((root/name).c_str(),O_WRONLY);assert(fd>=0);unsigned char value=1;assert(pwrite(fd,&value,1,0)==1&&!fsync(fd));close(fd);reject([&]{file.ReadRange(0,8,old);});}
   // Retain the ORIGINAL descriptor observation while waiting for another
   // reader. A fresh observation after the wait would silently accept this
   // intervening write instead of rejecting it at the final read fence.
   {
    auto file=dir.Open(name,16);const auto original=file.OpenedStamp();
    std::mutex gate;std::unique_lock held{gate};std::atomic<bool> waiting{};bool refused=false;
    std::thread reader([&]{waiting=true;std::unique_lock pending{gate};try{(void)file.ReadRange(0,8,original);}catch(const std::exception&){refused=true;}});
    while(!waiting.load())std::this_thread::yield();
    const int fd=open((root/name).c_str(),O_WRONLY|O_NOFOLLOW|O_CLOEXEC);assert(fd>=0);unsigned char value=2;
    assert(pwrite(fd,&value,1,0)==1&&!fsync(fd));close(fd);held.unlock();reader.join();assert(refused);
   }
   fs::remove(root/name);
   BbFexDisk::ShardProofs bounded;for(size_t i=0;i<8192;++i)bounded.Put(i,std::make_shared<BbFexDisk::VerifiedShard>());assert(bounded.Bytes()<=BbFexDisk::ShardProofs::MaxBytes&&bounded.Churn()[0]>0);
   assert(!bounded.Find(0,{}));auto newest=bounded.Find(8191,{});assert(newest);auto changed=newest->stamp;changed.value.st_size=1;assert(!bounded.Find(8191,changed)&&bounded.Churn()[1]==1);
   // Root + >256 ranges remain ONE original logical shard, within the same
   // byte budget. A native-file change invalidates every proof in that group.
   BbFexDisk::ShardProofs grouped;grouped.Put(4,std::make_shared<BbFexDisk::VerifiedShard>());
   for(size_t i=0;i<384;++i)grouped.Put((size_t{5}<<32)|i,std::make_shared<BbFexDisk::VerifiedShard>());
   assert(grouped.Churn()[0]==0&&grouped.Find(4,{})&&grouped.Find((size_t{5}<<32)|0,{})&&grouped.Find((size_t{5}<<32)|383,{}));
   assert(grouped.Bytes()<=BbFexDisk::ShardProofs::MaxBytes);
   assert(!grouped.Find(size_t{5}<<32,changed)&&!grouped.Find(4,{})&&!grouped.Find((size_t{5}<<32)|383,{}));
   assert(grouped.Churn()[1]==1);
   // One large group evicts its own oldest ranges, never grows past 2MiB.
   for(size_t i=0;i<4;++i){auto p=std::make_shared<BbFexDisk::VerifiedShard>();p->metadata.blocks.reserve(20000);grouped.Put((size_t{5}<<32)|i,p);assert(grouped.Bytes()<=BbFexDisk::ShardProofs::MaxBytes);}
   assert(!grouped.Find(size_t{5}<<32,{})&&grouped.Find((size_t{5}<<32)|3,{})&&grouped.Churn()[0]>0);
   // Root replacement with a new stamp must not keep old unit proofs.
   auto replacement=std::make_shared<BbFexDisk::VerifiedShard>();replacement->stamp=changed;grouped.Put(4,replacement);
   assert(grouped.Find(4,changed)&&!grouped.Find((size_t{5}<<32)|3,changed));
   // Hold the real JIT write lock: complete disk read + checksum + structural
   // admission must finish on another thread before it can publish any code.
   auto* second_thread=ctx->CreateThread(address+8192,rsp);assert(second_thread);
   std::unique_lock invalidation{ctx->GetCodeInvalidationMutex()};std::unique_lock held{impl->CodeBufferWriteMutex};std::atomic<bool> finished{},second_finished{};uintptr_t prepared{},second_prepared{};
   std::thread io([&]{prepared=handler->PreparedDisk->Load(t,address);finished=true;});
   const auto until=std::chrono::steady_clock::now()+std::chrono::seconds(3);
   while(!handler->PreparedDisk->ProofBytes()&&!finished&&std::chrono::steady_clock::now()<until)std::this_thread::sleep_for(std::chrono::milliseconds(1));
   const bool verified_before_writer=handler->PreparedDisk->ProofBytes()>0&&!finished;
   const auto first_proof_bytes=handler->PreparedDisk->ProofBytes();
   std::thread other([&]{second_prepared=handler->PreparedDisk->Load(second_thread,address+8192);second_finished=true;});
   const auto second_until=std::chrono::steady_clock::now()+std::chrono::seconds(3);
   while(handler->PreparedDisk->ProofBytes()<=first_proof_bytes&&!second_finished&&std::chrono::steady_clock::now()<second_until)std::this_thread::sleep_for(std::chrono::milliseconds(1));
   const bool second_verified_before_writer=handler->PreparedDisk->ProofBytes()>first_proof_bytes&&!second_finished;
   held.unlock();invalidation.unlock();io.join();other.join();assert(verified_before_writer&&second_verified_before_writer&&prepared&&second_prepared);ctx->DestroyThread(second_thread);
  }
  auto execute=[&](uint64_t off,uint64_t expected){
   AetherPS4::Fex::BridgeSyscallHandler::InvocationState call;AetherPS4::Fex::BridgeSyscallHandler::InvocationScope invoke(*handler,call,t);AetherPS4::Fex::FexExecutionSignalScope signal(*ctx,t,&signals,handler.get());
   t->CurrentFrame->State.rip=address+off;t->CurrentFrame->State.gregs[FEXCore::X86State::REG_RSP]=rsp;ctx->ExecuteThread(t);assert(!handler->FailureResult(call)&&t->CurrentFrame->State.gregs[FEXCore::X86State::REG_RAX]==expected);
  };
  if(mode=="load-packed-fallback-concurrent"){
   const auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   const auto entry=std::find_if(d.entries.begin(),d.entries.end(),[](auto e){return e.guest==0;});
   assert(entry!=d.entries.end());
   const auto affected=entry->shard;
   auto& loader=static_cast<BbFexDisk::Loader&>(*handler->PreparedDisk);
   auto* second=ctx->CreateThread(address,rsp);assert(second);
   auto attempt=[&]{
    std::atomic<unsigned> ready{};
    std::array<uintptr_t,2> result{};
    auto load=[&](size_t index,auto* thread){
     ++ready;
     while(ready.load()!=2)std::this_thread::yield();
     result[index]=loader.Load(thread,address);
    };
    std::thread first([&]{load(0,t);});
    std::thread other([&]{load(1,second);});
    first.join();other.join();
    return result;
   };
   const auto recovered=attempt();
   assert(recovered[0]&&recovered[0]==recovered[1]&&loader.Hits()==1);
   const auto first_attempts=loader.PackedAttemptFailures();
   assert(first_attempts>=1&&first_attempts<=2&&loader.ContainerFallbacks()==1&&
          !fs::exists(root/"repair-requests.bin"));
   const auto loose=root/BbFexDisk::Filename(d.shards[affected].seeds);
   fs::rename(loose,fs::path(loose.string()+".preserved-after-fallback"));
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}
   const auto failed=attempt();
   assert(!failed[0]&&!failed[1]&&loader.Hits()==1);
   const auto request=BbFexDisk::Read(root/"repair-requests.bin",16);
   assert(request.size()==sizeof(uint64_t));
   uint64_t repair{};memcpy(&repair,request.data(),sizeof(repair));assert(repair==affected);
   ctx->DestroyThread(second);
   execute(0,22);execute(8192,57);assert(calls==1&&loader.Hits()==2);
   std::printf("FEX_PREPARED concurrent-packed-attempts=%llu single-recovery-decision=1 single-publication=1 single-shard-request=1 own-JIT=1 unaffected-shard-native=1\n",(unsigned long long)first_attempts);
  }else{
   execute(0,22);execute(8192,57);assert(calls==1);
  }
  if(mode=="load-packed-fallback-repeat"){
   const auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   const auto route=[&](uint64_t guest){
    const auto entry=std::find_if(d.entries.begin(),d.entries.end(),[&](auto e){return e.guest==guest;});
    assert(entry!=d.entries.end());return entry->shard;
   };
   const auto affected=route(0);assert(affected==route(0x700)&&affected!=route(8192));
   auto& loader=static_cast<BbFexDisk::Loader&>(*handler->PreparedDisk);
   assert(loader.Hits()==2&&loader.ContainerFallbacks()==1&&!fs::exists(root/"repair-requests.bin"));
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}
   execute(0,22);
   assert(loader.Hits()==3&&loader.ContainerFallbacks()==1);
   execute(0x700,85);
   assert(loader.Hits()==5&&loader.ContainerFallbacks()==1);
   const auto loose=root/BbFexDisk::Filename(d.shards[affected].seeds);
   fs::rename(loose,fs::path(loose.string()+".preserved-after-fallback"));
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}
   execute(0,22);assert(loader.Hits()==5&&fs::exists(root/"repair-requests.bin"));
   execute(8192,57);assert(loader.Hits()==6&&loader.ContainerFallbacks()==1);
   std::puts("FEX_PREPARED single-packed-failure=1 same-shard-loose-preferred=1 dual-fault-own-JIT=1 unaffected-shard-native=1");
  }
  if(mode=="load-deferred-unused-entry"||mode=="load-deferred-unused-page"){
   assert(handler->PreparedDisk->Hits()==2&&!fs::exists(root/"repair-requests.bin"));
   std::printf("FEX_PREPARED deferred-unselected-admission=1 selected-native-hits=2 mode=%s\n",mode.c_str());
  }
  if(mode=="load-deferred-entry"||mode=="load-deferred-page-tail"){
   assert(handler->PreparedDisk->Hits()==1);
   std::printf("FEX_PREPARED selected-directory-refusal=1 unaffected-shard-native-hit=1 actual-own-JIT=1 mode=%s\n",mode.c_str());
  }
  if(mode=="load-other-metadata-corrupt"){assert(handler->PreparedDisk->Hits()==2);execute(0x600,85);assert(handler->PreparedDisk->Hits()==2);}
  if(mode=="load-bad-catalog"||mode=="load-missing-catalog")assert(handler->PreparedDisk->Hits()==1&&handler->PreparedDisk->WholeReads()==0);
  if(mode=="load-paged-unit-catalog-corrupt"||mode=="load-paged-unit-catalog-missing"){
   // Prime the actual native root before corrupting/removing only this unit's
   // metadata. The native file/stamp remains unchanged: a retained old unit
   // proof would mask this fault. Private unit admission must observe it.
   const auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   const auto route=std::find_if(d.entries.begin(),d.entries.end(),[](auto e){return e.guest==8192;});assert(route!=d.entries.end());const auto& meta=d.shards[route->shard];assert(meta.catalog_root_bytes);
   const auto path=root/BbFexDisk::CatalogFilename(meta.catalog_hash);const auto catalog=BbFexDisk::Read(path,16u<<20);const auto routing=BbFexDisk::DecodePagedRoot(std::span(catalog).first(meta.catalog_root_bytes),meta,d.key,{32768,f.sections,GIT_HASH});const auto range=routing->catalog_ranges[routing->Select(8192)];
   if(mode=="load-paged-unit-catalog-missing")fs::rename(path,fs::path(path.string()+".preserved-after-prime"));
   else{
    const int fd=open(path.c_str(),O_RDWR|O_NOFOLLOW|O_CLOEXEC);assert(fd>=0);unsigned char value{};const auto at=off_t(range.offset+range.bytes-1);
    assert(pread(fd,&value,1,at)==1);value^=1;assert(pwrite(fd,&value,1,at)==1&&!fsync(fd));close(fd);
   }
   const auto hits=handler->PreparedDisk->Hits(),native=handler->PreparedDisk->NativeBytes();
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}execute(8192,57);
   assert(handler->PreparedDisk->Hits()==hits&&handler->PreparedDisk->NativeBytes()==native&&fs::exists(root/"repair-requests.bin"));
   execute(0,22);assert(handler->PreparedDisk->Hits()==hits+1); // other root still native
   std::puts("FEX_PREPARED private-unit-after-prime-revalidation=1 native-stamp-unchanged=1 selected-refusal=1 local-repair=1 unaffected-native=1 own-JIT=1");
  }
  if(mode=="load-paged-unit-concurrent"){
   // Same confirmed root and same actual unit on two FEX threads. Keep BOTH
   // original JIT locks held: independent private reads must finish first;
   // after release, only one publisher owns code and the other reuses it.
   const auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   const auto route=std::find_if(d.entries.begin(),d.entries.end(),[](auto e){return e.guest==8192;});assert(route!=d.entries.end());const auto& meta=d.shards[route->shard];assert(meta.catalog_root_bytes);
   const auto proof=SelectedCatalog(root,meta,d.key,{32768,f.sections,GIT_HASH},8192);const auto unit=proof->units[proof->Select(8192)];const auto bytes=unit.end-unit.begin;
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}
   auto* first=ctx->CreateThread(address+8192,rsp);auto* second=ctx->CreateThread(address+8192,rsp);assert(first&&second);
   const auto native=handler->PreparedDisk->NativeBytes(),catalogs=handler->PreparedDisk->CatalogReads(),hits=handler->PreparedDisk->Hits();const auto retained=handler->PreparedDisk->ProofBytes();
   std::unique_lock invalidation{ctx->GetCodeInvalidationMutex()};std::unique_lock held{impl->CodeBufferWriteMutex};std::atomic<bool> done{},other_done{};uintptr_t one{},two{};
   std::thread a([&]{one=handler->PreparedDisk->Load(first,address+8192);done=true;});std::thread b([&]{two=handler->PreparedDisk->Load(second,address+8192);other_done=true;});
   const auto until=std::chrono::steady_clock::now()+std::chrono::seconds(3);
   while(handler->PreparedDisk->NativeBytes()<native+2*bytes&&!done&&!other_done&&std::chrono::steady_clock::now()<until)std::this_thread::sleep_for(std::chrono::milliseconds(1));
   const bool private_before_JIT=handler->PreparedDisk->NativeBytes()==native+2*bytes&&!done&&!other_done;
   held.unlock();invalidation.unlock();a.join();b.join();assert(private_before_JIT&&one&&one==two);
   assert(handler->PreparedDisk->Hits()==hits+1&&handler->PreparedDisk->CatalogReads()==catalogs+2&&handler->PreparedDisk->ProofBytes()==retained);
   ctx->DestroyThread(first);ctx->DestroyThread(second);
   std::puts("FEX_PREPARED concurrent-private-unit-reads=2 root-retained=1 no-unit-LRU=1 original-JIT-locks=1 single-publication=1 race-reuse=1");
  }
  if(mode=="load-file-changed"){
   auto d=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   auto e=std::find_if(d.entries.begin(),d.entries.end(),[](auto e){return e.guest==8192;});assert(e!=d.entries.end());auto name=root/BbFexDisk::Filename(d.shards[e->shard].seeds);
   const auto& meta=d.shards[e->shard];auto proof=SelectedCatalog(root,meta,d.key,{32768,f.sections,GIT_HASH},8192);const auto& unit=proof->units[proof->Select(8192)];
   const int fd=open(name.c_str(),O_RDWR|O_NOFOLLOW|O_CLOEXEC);assert(fd>=0);unsigned char byte{};const auto at=off_t(4096+proof->metadata.code_offset+unit.begin+sizeof(FEXCore::CPU::CPUBackend::JITCodeHeader));assert(pread(fd,&byte,1,at)==1);byte^=1;assert(pwrite(fd,&byte,1,at)==1&&!fsync(fd));close(fd);
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}execute(8192,57);assert(handler->PreparedDisk->WholeReads()==0);
   std::puts("FEX_PREPARED changed-file invalidates-proof=1 unit-revalidation=1 safe-own-JIT=1");
  }
  if(load){
   // Validate the original emitted unit boundaries, not inferred guest spans.
   const auto directory=BbFexDisk::Decode(BbFexDisk::Read(root/"directory.bin",96u<<20),BbCpuCache::Key(identity),32768);
   BbFexDisk::OwnedDirectory original_files(root,true);
   if(fs::exists(root/"container-index.bin")){
    const auto raw=BbFexDisk::Read(root/"directory.bin",BbFexDisk::MaxDirectoryBytes);BbFexDisk::Digest digest{};memcpy(digest.data(),raw.data()+raw.size()-32,32);
    try{original_files.ConfigureContainers(BbFexDisk::Read(root/"container-index.bin",BbFexDisk::ContainerIndex::MaxBytes),directory,digest);}catch(const std::exception&){}
   }
   for(size_t shard_number=0;shard_number<directory.shards.size();++shard_number){
    const auto& shard=directory.shards[shard_number];
    if(!shard.file_bytes)continue;
    auto original=original_files.OpenPart(shard_number,false,BbFexDisk::Filename(shard.seeds),shard.file_bytes,BbCpuCache::MaxPayload+4096);auto file=original.ReadRange(0,shard.file_bytes,original.OpenedStamp());auto raw=std::span<const std::byte>(file).subspan(4096);
    auto checked=BbCacheValidation::Validate(raw,{32768,f.sections,GIT_HASH});assert(checked);auto bytes=raw.subspan(checked->code_offset,checked->code_bytes);
    auto units=BbFexDisk::CompiledUnits(bytes,*checked);assert(!units.empty());
    if(shard.catalog_bytes){
     auto full=BbFexDisk::MakeCatalog(file,*checked);auto catalog=BbFexDisk::EncodeCatalog(full,shard,directory.key,32768,GIT_HASH);auto flat=shard;flat.catalog_bytes=catalog.size();flat.catalog_hash=BbCpuCache::Hash(catalog);flat.catalog_root_bytes=0;auto proof=BbFexDisk::DecodeCatalog(catalog,flat,directory.key,{32768,f.sections,GIT_HASH});assert(proof->units.size()==units.size());
     auto reject_catalog=[&](std::vector<std::byte> data,bool rehash){auto meta=flat;if(rehash){meta.catalog_bytes=data.size();meta.catalog_hash=BbCpuCache::Hash(data);}bool caught=false;try{BbFexDisk::DecodeCatalog(data,meta,directory.key,{32768,f.sections,GIT_HASH});}catch(const std::exception&){caught=true;}assert(caught);};
     auto changed=catalog;changed.back()^=std::byte{1};reject_catalog(changed,false);
     changed=catalog;changed[8]^=std::byte{1};reject_catalog(changed,true); // incompatible full identity
     changed=catalog;changed[72]^=std::byte{1};reject_catalog(changed,true); // compiler identity, even with a valid outer digest
     changed=catalog;uint64_t outside=32768;memcpy(changed.data()+148,&outside,8);reject_catalog(changed,true); // guest entry outside registered code
     changed=catalog;changed.push_back(std::byte{});reject_catalog(changed,true);changed=catalog;changed.resize(147);reject_catalog(changed,true);
    }
    if(shard.catalog_root_bytes){
     auto original=original_files.OpenPart(shard_number,true,BbFexDisk::CatalogFilename(shard.catalog_hash),shard.catalog_bytes,16u<<20);auto file=original.ReadRange(0,shard.catalog_bytes,original.OpenedStamp());auto prefix=std::span(file).first(shard.catalog_root_bytes);auto routing=BbFexDisk::DecodePagedRoot(prefix,shard,directory.key,{32768,f.sections,GIT_HASH});
     auto reject_root=[&](std::vector<std::byte> data,bool rehash){auto meta=shard;if(rehash){meta.catalog_root_bytes=data.size();meta.catalog_hash=BbCpuCache::Hash(data);}bool caught=false;try{BbFexDisk::DecodePagedRoot(data,meta,directory.key,{32768,f.sections,GIT_HASH});}catch(const std::exception&){caught=true;}assert(caught);};
     auto changed=std::vector<std::byte>(prefix.begin(),prefix.end());changed.back()^=std::byte{1};reject_root(changed,false);
     for(size_t field:{size_t(8),size_t(72)}){changed.assign(prefix.begin(),prefix.end());changed[field]^=std::byte{255};reject_root(changed,true);}
     changed.assign(prefix.begin(),prefix.end());uint64_t outside_guest=32768;memcpy(changed.data()+148,&outside_guest,8);reject_root(changed,true);
     changed.assign(prefix.begin(),prefix.end());uint64_t bad=file.size()+8;const auto descriptors=148+16*routing->catalog_routes.size();memcpy(changed.data()+descriptors+24,&bad,8);reject_root(changed,true);
     changed.assign(prefix.begin(),prefix.end());changed.push_back(std::byte{});reject_root(changed,true);
     for(size_t i=0;i<routing->units.size();++i){auto range=routing->catalog_ranges[i];auto raw=std::span(file).subspan(range.offset,range.bytes);auto loaded=BbFexDisk::DecodePagedUnit(raw,*routing,i,shard,directory.key,{32768,f.sections,GIT_HASH});assert(loaded->units.size()==1);
      auto bytes=std::vector<std::byte>(raw.begin(),raw.end());bytes.back()^=std::byte{1};bool caught=false;try{BbFexDisk::DecodePagedUnit(bytes,*routing,i,shard,directory.key,{32768,f.sections,GIT_HASH});}catch(const std::exception&){caught=true;}assert(caught);
      if(routing->units.size()>1){const auto other=(i+1)%routing->units.size();auto wrong=*routing;wrong.catalog_ranges[i]=routing->catalog_ranges[other];const auto& ext=wrong.catalog_ranges[i];caught=false;try{BbFexDisk::DecodePagedUnit(std::span(file).subspan(ext.offset,ext.bytes),wrong,i,shard,directory.key,{32768,f.sections,GIT_HASH});}catch(const std::exception&){caught=true;}assert(caught);}
     }
    }
    auto reject=[&](std::vector<std::byte> changed,BbCacheValidation::Validated metadata){bool caught=false;try{(void)BbFexDisk::CompiledUnits(changed,metadata);}catch(const std::exception&){caught=true;}assert(caught);};
    auto changed=std::vector<std::byte>(bytes.begin(),bytes.end());uint32_t outside=0xfffffff8;memcpy(changed.data(),&outside,4);reject(changed,*checked);
    changed.assign(bytes.begin(),bytes.end());size_t huge=bytes.size()+1;memcpy(changed.data()+units[0].code_end,&huge,sizeof(huge));reject(changed,*checked);
    auto metadata=*checked;metadata.blocks[0].host=units[0].code_end;reject({bytes.begin(),bytes.end()},metadata);
    metadata=*checked;metadata.relocs.push_back({units[0].end-4,0,0,0});reject({bytes.begin(),bytes.end()},metadata);
    changed.assign(bytes.begin(),bytes.end());changed[units[0].code_end+offsetof(FEXCore::CPU::CPUBackend::JITCodeTail,SingleInst)]=std::byte{2};reject(changed,*checked);
   }
   assert(handler->PreparedDisk->Hits()>=2);const auto before=impl->LatestOffset;
   assert(handler->PreparedDisk->CopiedBytes()<4096); // no whole-shard payload inflation
   assert(!t->LookupCache->FindBlock(t,address+0x600)); // same shard, unused unit stays unloaded
   const auto warm_reads=handler->PreparedDisk->ReadBytes(),warm_catalogs=handler->PreparedDisk->CatalogReads();
   execute(0,22);execute(8192,57);assert(impl->LatestOffset==before&&handler->PreparedDisk->ReadBytes()==warm_reads&&handler->PreparedDisk->CatalogReads()==warm_catalogs);
   const auto root_only_before=handler->PreparedDisk->ProofBytes();
   if(mode=="load-paged-root-only"){
    BbFexDisk::ShardProofs only_roots;std::set<size_t> seen;
    for(uint64_t guest:{uint64_t{0},uint64_t{8192}}){const auto entry=std::find_if(directory.entries.begin(),directory.entries.end(),[&](auto e){return e.guest==guest;});assert(entry!=directory.entries.end());
     if(seen.insert(entry->shard).second){const auto& meta=directory.shards[entry->shard];assert(meta.catalog_root_bytes);auto raw=BbFexDisk::Read(root/BbFexDisk::CatalogFilename(meta.catalog_hash),16u<<20);auto routing=BbFexDisk::DecodePagedRoot(std::span(raw).first(meta.catalog_root_bytes),meta,directory.key,{32768,f.sections,GIT_HASH});only_roots.Put(entry->shard,routing);}
    }
    assert(root_only_before==only_roots.Bytes()); // exact retained allocations, no hidden unit proof
   }
   const auto source_entry=std::find_if(directory.entries.begin(),directory.entries.end(),[](auto e){return e.guest==0x700;});assert(source_entry!=directory.entries.end());const bool paged=directory.shards[source_entry->shard].catalog_root_bytes;const auto reads_before_unit=paged?handler->PreparedDisk->NativeBytes():handler->PreparedDisk->ReadBytes();execute(0x700,85);assert((paged?handler->PreparedDisk->NativeBytes():handler->PreparedDisk->ReadBytes())-reads_before_unit==216); // two 108-byte units, not two full shards
   execute(0x600,85);const auto linked=impl->LatestOffset;execute(0x700,85);execute(0x600,85);assert(impl->LatestOffset==linked);
   if(mode=="load-paged-root-only"){assert(handler->PreparedDisk->ProofBytes()==root_only_before);std::puts("FEX_PREPARED exact-root-retention-only=1 selected-unit-private=1 additional-same-root-units-no-retention=1");}
   // Existing whole-buffer clear removes both cached and newly JIT'd links.
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}assert(!t->LookupCache->FindBlock(t,address)&&!t->LookupCache->FindBlock(t,address+0x6600));
   code[0x6601]=102;execute(0x600,102);
   // Existing precise invalidation must not resurrect old source-page bytes.
   {std::scoped_lock lock{ctx->GetCodeInvalidationMutex()};ctx->InvalidateCodeBuffersCodeRange(address,16384);ctx->InvalidateThreadCachedCodeRange(t,address,16384);}
   code[1]=9;execute(0,24);
   // Model an almost-full ORIGINAL buffer without changing its real capacity:
   // a 136-byte unit fits while its 4096-byte shard does not. Then verify an
   // actually insufficient remainder returns to the original JIT/rotation path.
   assert(!t->LookupCache->FindBlock(t,address+8192));auto buffer=impl->GetLatest();impl->LatestOffset=buffer->UsableSize()-256;
   const auto copied=handler->PreparedDisk->CopiedBytes();assert(handler->PreparedDisk->Load(t,address+8192));assert(handler->PreparedDisk->CopiedBytes()-copied==136);execute(8192,57);
   {FEXCore::Allocator::ScopedJITWriteProtect write;ctx->ClearCodeCache(t);}buffer=impl->GetLatest();impl->LatestOffset=buffer->UsableSize()-32;
   assert(!handler->PreparedDisk->Load(t,address+8192));execute(8192,57);
   assert(handler->PreparedDisk->WholeReads()==(mode=="load-legacy"?2:0)&&handler->PreparedDisk->ProofBytes()<=BbFexDisk::ShardProofs::MaxBytes);
   std::puts("FEX_PREPARED authored normal-budget=1 relocated=1 actual-HLE=1 demand-copy=1 warm-no-codegen=1 backpatch=1 clear=1 changed-page-own-JIT=1 unit-boundary-negatives=1 unit-fits-shard-does-not=1 own-JIT-budget-fallback=1");
  }else std::printf("FEX_PREPARED authored refusal-safe-own-JIT=1 mode=%s\n",mode.c_str());
 }
 handler->UnregisterThread(t);ctx->DestroyThread(t);ctx.reset();munmap(memory,32768);AetherPS4::Fex::FexConfigLease::Release();
}
