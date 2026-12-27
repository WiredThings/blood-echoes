// SPDX-License-Identifier: MIT
#pragma once
#include "fex_disk_io.h"
#include <chrono>
#include <thread>
#include <condition_variable>

namespace BbFexDisk {
// Optional local I/O hint only. Every subsequent Load reopens/revalidates through
// the ordinary path. No code, decoded proofs or cache entries are published.
struct EntryPages {
 static constexpr size_t MaxPages=4096, PageSize=16384, MaxRanges=8192;
 static constexpr size_t MaxBytes=44+MaxRanges*8+32, MaxRequested=64u<<20;
 bool narrow{};
 static std::pair<size_t,size_t> Bounds(uint32_t mask,size_t bytes){
  Require(mask&&bytes&&bytes<=PageSize,"FEX hint empty interval");
  const size_t first=512*std::countr_zero(mask);
  const size_t last=std::min<size_t>(bytes,512*std::bit_width(mask));
  Require(first<last,"FEX hint interval outside page");
  return {first,last-first};
 }
 uint32_t trigger{};
 std::vector<uint32_t> pages,masks;
 size_t retained{};
 template<class Layout> static EntryPages Decode(std::span<const std::byte> data,const Layout& index){
  Require(data.size()>=80&&data.size()<=MaxBytes&&data.size()%4==0,"FEX hint size");
  const auto sum=BbCpuCache::Hash(data.first(data.size()-32));
  const bool narrow=!memcmp(data.data(),"BFXHINT3",8);
  const bool compact=narrow||!memcmp(data.data(),"BFXHINT2",8);
  const size_t stride=compact?8:4;
  Require((data.size()-76)%stride==0&&(data.size()-76)/stride<=(narrow?MaxRanges:MaxPages),"FEX hint count");
  Require((compact||!memcmp(data.data(),"BFXHINT1",8))&&index.Matches(data.subspan(8,32))&&
          !memcmp(data.data()+data.size()-32,sum.data(),32),"FEX hint identity");
  auto word=[&](size_t at){
   uint32_t value=0;
   for(unsigned i=0;i<4;++i)value|=uint32_t(std::to_integer<unsigned>(data[at+i]))<<(8*i);
   return value;
  };
  EntryPages result;
  result.narrow=narrow;
  size_t requested=0;
  result.trigger=word(40);
  Require(result.trigger&&result.trigger<=MaxEntries,"FEX hint progress");
  result.pages.reserve((data.size()-76)/stride);
  for(size_t pos=44;pos<data.size()-32;pos+=stride){
   const auto page=word(pos);
   Require(result.pages.empty()||result.pages.back()<page,"FEX hint order");
   const auto range=index.PageRange(page,PageSize);
   if(compact){
    const auto mask=word(pos+4);
    Require(mask&&(uint64_t(mask)>>((range.bytes+511)/512))==0,"FEX hint block outside pack");
    result.retained+=512*std::popcount(mask);
    Require(result.retained<=(narrow?EntryWindow::MaxBytes:16u<<20),"FEX hint retention limit");
    requested+=narrow?Bounds(mask,range.bytes).second:range.bytes;
    Require(requested<=MaxRequested,"FEX hint read limit");
    result.masks.push_back(mask);
   }
   result.pages.push_back(page);
  }
  return result;
 }
};

// The loose layout uses a logical file number and 11 bits of page
// offset. Packed layouts keep their existing physical page coordinates.
struct LooseLayout {
 const Directory& directory;
 Digest digest;
 struct Range {std::string name;size_t offset,bytes,physical_bytes;};
 std::span<const std::byte> Identity()const{return std::as_bytes(std::span(digest));}
 bool Matches(std::span<const std::byte> value)const{
  return value.size()==32&&!memcmp(value.data(),digest.data(),32);
 }
 Range PageRange(uint32_t page,size_t size)const{
  const auto& meta=directory.shards.at(page>>12);
  const bool catalog=(page>>11)&1;
  const auto total=catalog?meta.catalog_bytes:meta.file_bytes;
  const size_t offset=size*(page&2047);
  Require(size==16384&&offset<total&&total<(32u<<20),"FEX loose hint bounds");
  return {ShardFilename(catalog?meta.catalog_hash:meta.seeds,catalog),offset,
          std::min<size_t>(size,total-offset),size_t(total)};
 }
};
struct EntryLearner {
 // Capture a bounded unordered working set, never inputs, timestamps or
 // executable bytes. This hit window is calibrated for the Blood Echoes
 // transition. Short sessions leave no partial plan behind.
 static constexpr uint32_t Trigger=53760,Startup=31232;
 // Start the packed startup read 1024 hits before the busy catalog range.
 // Keep the original scene-entry plan and its identity independent.
 const bool startup;
 explicit EntryLearner(bool early=false):startup(early){}
 uint32_t Begin()const{return startup?Startup+1024:Trigger;}
 uint32_t Finish()const{return (startup?Startup:Trigger)+3584;}
 std::mutex mutex;
 std::map<uint32_t,uint32_t> rows;
 size_t retained{},requested{};
 bool sealed{};
 void Add(size_t slot,const FileStamp& stamp,size_t offset,size_t bytes){
  const auto shift=stamp.physical_bytes?16:11;
  size_t start=stamp.offset+offset;
  while(bytes){
   const auto within=start%16384;
   const auto n=std::min(bytes,16384-within);
   const auto first=within/512,last=(within+n-1)/512;
   const uint32_t key=(slot<<shift)+(start>>14);
   const auto it=rows.find(key);
   if(it==rows.end()&&rows.size()>=EntryPages::MaxRanges)return;
   uint32_t old=it==rows.end()?0:it->second;
   const auto next=old|((~uint32_t{0}<<first)&(~uint32_t{0}>>(31-last)));
   const auto cost=[](uint32_t mask)->size_t{return mask?EntryPages::Bounds(mask,16384).second:0;};
   size_t grow=512*std::popcount(next^old),read=cost(next)-cost(old);
   if(retained+grow>EntryWindow::MaxBytes||requested+read>EntryPages::MaxRequested)return;
   retained+=grow;requested+=read;rows[key]=next;
   bytes-=n;start+=n;
  }
 }
 template<class Layout> void Save(const OwnedDirectory& files,const Layout& layout){
  if(rows.empty())return;
  std::vector<std::byte> raw(44+8*rows.size()+32);
  memcpy(raw.data(),"BFXHINT3",8);memcpy(raw.data()+8,layout.Identity().data(),32);
  size_t pos=40;
  auto put=[&](uint32_t n){for(int i=0;i<4;++i)raw[pos++]=std::byte(n>>(8*i));};
  put(startup?Startup:Trigger);
  for(auto [page,mask]:rows){put(page);put(mask);}
  auto sum=BbCpuCache::Hash(std::span(raw).first(pos));memcpy(raw.data()+pos,sum.data(),32);
  auto checked=EntryPages::Decode(raw,layout);
  if(files.PublishHint(raw,startup))std::fprintf(stderr,"FEX %s learned pages=%zu retained=%zu\n",startup?"startup":"entry",rows.size(),checked.retained);
 }
};
class EntryReadAhead {
 EntryPages plan;
 const char* Label()const{return plan.trigger==EntryLearner::Startup?"startup":"entry";}
 std::atomic<bool> started{},stop{};
 std::thread worker;
 std::mutex mutex;
 std::condition_variable wake;
 std::shared_ptr<const EntryWindow> window;
 std::atomic<bool> expired{},published{};
 template<class Layout> void Run(const fs::path& root,const Layout& index)noexcept{
  constexpr bool loose=std::is_same_v<Layout,LooseLayout>;
  constexpr int shift=loose?11:16;
  try{
   const auto start=std::chrono::steady_clock::now();
   OwnedDirectory source(root);
   size_t total=0;
   std::shared_ptr<EntryWindow> staged;
   if(plan.retained){
    staged=std::make_shared<EntryWindow>();
    staged->data.reserve(plan.retained);
    staged->rows.reserve(plan.pages.size());
   }
   for(auto it=plan.pages.begin();it!=plan.pages.end();){
    const auto slot=*it>>shift;
    const auto part=index.PageRange(*it,EntryPages::PageSize);
    auto input=source.Open(part.name,ContainerIndex::MaxSegmentBytes);
    const auto stamp=input.OpenedStamp();
    if(staged){
     if constexpr(loose)staged->loose.emplace(slot,stamp);
     else staged->stamps.at(slot)=stamp;
    }
    Require(size_t(stamp.value.st_size)==part.physical_bytes,"FEX hint size changed");
    do{
     if(stop.load()||expired.load()||std::chrono::steady_clock::now()-start>std::chrono::seconds(2)){
      std::fprintf(stderr,"FEX %s hints cancelled bytes=%zu\n",Label(),total);return;
     }
     const size_t position=it-plan.pages.begin();
     const auto page=*it++;
     const auto range=index.PageRange(page,EntryPages::PageSize);
     // The sparse format keeps one pread per touched page but requests
     // only its first through last selected block, including any gaps.
     const auto [skip,count]=plan.narrow?EntryPages::Bounds(plan.masks.at(position),range.bytes)
                                        :std::pair<size_t,size_t>{0,range.bytes};
     auto bytes=input.ReadRange(range.offset+skip,count,stamp);
     total+=bytes.size();
     if(staged)staged->Append(page,plan.masks.at(position),bytes,skip);
    }while(it!=plan.pages.end()&&(*it>>shift)==slot);
   }
   std::fprintf(stderr,"FEX %s hints complete pages=%zu bytes=%zu ms=%.3f\n",Label(),plan.pages.size(),total,
                std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count());
   if(staged){
    Require(staged->data.size()==plan.retained,"FEX entry window size");
    std::unique_lock lock{mutex};
    if(stop||expired)return;
    window=staged;
    published=true;
    wake.wait_until(lock,start+std::chrono::seconds(8),[&]{return stop||expired;});
    published=false;
    window.reset();
    lock.unlock();
    std::fprintf(stderr,"FEX %s window retired retained=%zu served=%zu fallback=%zu\n",Label(),
                 plan.retained,staged->served.load(),staged->fallbacks.load());
   }
  }catch(...){std::fprintf(stderr,"FEX entry hints stopped; normal reads retained\n");}
 }
public:
 explicit EntryReadAhead(EntryPages input):plan(std::move(input)){}
 ~EntryReadAhead(){
  {std::scoped_lock lock{mutex};stop=true;}
  wake.notify_one();
  if(worker.joinable())worker.join();
 }
 std::shared_ptr<const EntryWindow> Snapshot(){
  if(!published.load())return {};
  std::scoped_lock lock{mutex};
  return expired.load()?nullptr:window;
 }
 static std::unique_ptr<EntryReadAhead> FromEnvironment(const ContainerIndex* index)noexcept{
  const char* dir=std::getenv("BB_FEX_QA_ENTRY_PAGES");
  if(!dir||!*dir||!index)return {};
  try{
   OwnedDirectory folder(dir);
   auto file=folder.Open("entry-pages.bin",EntryPages::MaxBytes);
   const auto stamp=file.OpenedStamp();
   auto data=file.ReadRange(0,size_t(stamp.value.st_size),stamp);
   return std::make_unique<EntryReadAhead>(EntryPages::Decode(data,*index));
  }catch(...){std::fprintf(stderr,"FEX entry hints ignored; normal reads retained\n");return {};}
 }
 template<class Layout> void Observe(uint64_t hits,const fs::path& root,const Layout& index)noexcept{
  if(hits<plan.trigger||expired.load(std::memory_order_relaxed))return;
  if(plan.retained&&hits>=plan.trigger+3840){
   if(!expired.load()){
    {std::scoped_lock lock{mutex};expired=true;}
    wake.notify_one();
   }
   return;
  }
  if(started.exchange(true))return;
  try{worker=std::thread([this,&root,&index]{Run(root,index);});}
  catch(...){std::fprintf(stderr,"FEX entry hints unavailable; normal reads retained\n");}
 }
};

// Two non-overlapping uses of the same optional hint format. Each read still
// goes through the normal file stamps and selected-unit verification.
struct EntryPhase {
 std::unique_ptr<EntryReadAhead> pages;
 std::unique_ptr<EntryLearner> learner;

 template<class Layout> void Load(OwnedDirectory& files,const Layout& layout,bool startup,bool quick){
  try{
   auto file=files.Open(OwnedDirectory::HintName(startup),EntryPages::MaxBytes);
   auto pin=file.OpenedStamp();
   auto plan=EntryPages::Decode(file.ReadRange(0,pin.value.st_size,pin),layout);
   Require(plan.narrow&&plan.trigger==(startup?EntryLearner::Startup:EntryLearner::Trigger),"FEX learned phase");
   pages=std::make_unique<EntryReadAhead>(std::move(plan));
  }catch(...){
   if(!quick)learner=std::make_unique<EntryLearner>(startup);
  }
 }
 template<class Layout> void Observe(uint64_t hits,const fs::path& root,OwnedDirectory& files,const Layout& layout)noexcept{
  if(pages)pages->Observe(hits,root,layout);
  else if(learner&&hits==learner->Finish())try{
   {std::scoped_lock lock{learner->mutex};learner->sealed=true;}
   learner->Save(files,layout);
   learner->rows.clear();
  }catch(...){std::fprintf(stderr,"FEX optional learning skipped\n");}
 }
};

}
