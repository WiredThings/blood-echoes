// Real cache implementation controls; no game, compiler payload or Metal.
#ifndef PROOF_HEADER
#define PROOF_HEADER "fex_verified_shard.h"
#endif
#include PROOF_HEADER
#include <cassert>
#include <chrono>
#include <cstdio>
#include <thread>
using namespace BbFexDisk;
static auto Proof(){return std::make_shared<VerifiedShard>();}
int main(int argc,char**argv){
 if(argc==2&&std::string_view(argv[1])=="benchmark"){
  ShardProofs cache;size_t hits=0,misses=0;
  const auto start=std::chrono::steady_clock::now();
  for(size_t pass=0;pass<100;++pass)for(size_t shard=0;shard<512;++shard){
   for(auto key:{shard,((shard+1)<<32)|size_t{3}}){
    if(cache.Find(key,{}))++hits;
    else{++misses;cache.Put(key,Proof());}
   }
  }
  const auto seconds=std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count();
  std::printf("{\"hits\":%zu,\"misses\":%zu,\"evictions\":%zu,\"accounted_bytes\":%zu,\"seconds\":%.6f}\n",hits,misses,cache.Churn()[0],cache.Bytes(),seconds);return 0;
 }
 ShardProofs cache;
 // More than the historical 256 shards fit in the unchanged byte budget.
 for(size_t shard=0;shard<512;++shard){cache.Put(shard,Proof());cache.Put(((shard+1)<<32)|3,Proof());}
 assert(cache.Churn()[0]==0&&cache.Bytes()<=ShardProofs::MaxBytes);
 for(size_t shard=0;shard<512;++shard)assert(cache.Find(shard,{})&&cache.Find(((shard+1)<<32)|3,{}));
 // Actual source-file identity still invalidates the complete logical shard.
 FileStamp changed{};changed.value.st_size=1;
 assert(!cache.Find(250,changed)&&!cache.Find((size_t{251}<<32)|3,{}));
 assert(cache.Churn()[1]==1&&cache.Find(251,{}));
 auto replacement=Proof();replacement->stamp=changed;cache.Put(251,replacement);
 assert(cache.Find(251,changed)&&!cache.Find(size_t{252}<<32|3,changed));
 // Concurrent find/insert/LRU splices cannot detach the index from its rows.
 std::thread a([&]{for(size_t n=0;n<4096;++n){cache.Put(n,Proof());cache.Find(n,{});}});
 std::thread b([&]{for(size_t n=0;n<4096;++n){cache.Find(n,{});cache.Put(n+4096,Proof());}});
 a.join();b.join();assert(cache.Bytes()<=ShardProofs::MaxBytes);
 // Byte-budget eviction, newest preservation and oversized refusal still work.
 for(size_t n=0;n<8192;++n)cache.Put(n,Proof());
 assert(cache.Churn()[0]>0&&!cache.Find(0,{})&&cache.Find(8191,{}));
 auto huge=Proof();huge->metadata.blocks.reserve(100000);cache.Put(0,huge);
 assert(cache.Churn()[2]>0&&!cache.Find(0,{})&&cache.Bytes()<=ShardProofs::MaxBytes);
 // The loader's retained descriptors consume a reservation from this SAME
 // limit. More proofs cannot accidentally create an independent 2MiB pool.
 ShardProofs reserved(ShardProofs::MaxBytes-OwnedDirectory::RetentionBudget);
 for(size_t n=0;n<8192;++n)reserved.Put(n,Proof());
 assert(reserved.Bytes()+OwnedDirectory::RetentionBudget<=ShardProofs::MaxBytes);
 std::puts("PASS proof retention, group invalidation, concurrency, byte eviction and oversized refusal");
}
