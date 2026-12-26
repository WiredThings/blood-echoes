// SPDX-License-Identifier: MIT
#include "fex_batch_partitions.h"
#include <cassert>
#include <cstdio>
using namespace BbFexDisk;
int main(){
 Digest key{},seed{};key[0]=1;seed[0]=2;Partitions::Rows rows{{seed,{32,16,8,4,2,1,129}}};
 auto bytes=Partitions::Encode(rows,key);assert(Partitions::Decode(bytes,key)==rows);
 assert(Partitions::Count(rows.begin()->second)==64);
 for(unsigned n=1;n<=64;++n){Partitions::Rows single{{seed,{uint8_t(n)}}};assert(Partitions::Decode(Partitions::Encode(single,key),key)==single);}
 auto reject=[&](std::vector<std::byte> data,bool rehash){if(rehash){assert(data.size()>=32);auto sum=BbCpuCache::Hash(std::span(data).first(data.size()-32));memcpy(data.data()+data.size()-32,sum.data(),32);}bool caught=false;try{Partitions::Decode(data,key);}catch(const std::exception&){caught=true;}assert(caught);};
 auto bad=bytes;bad.back()^=std::byte{1};reject(bad,false);
 bad=bytes;bad[8]^=std::byte{1};reject(bad,true); // complete native key
 bad=bytes;bad[80]=std::byte{63};reject(bad,true); // original request extent
 bad=bytes;bad[81]=std::byte{65};reject(bad,true); // partition count
 bad=bytes;bad[82]=std::byte{};reject(bad,true); // omitted seed interval
 bad=bytes;bad[82]=std::byte{130};reject(bad,true); // compound negative is forbidden
 bad=bytes;bad[82]=std::byte{65};reject(bad,true); // wider than a native batch
 bad=bytes;bad.insert(bad.end()-32,std::byte{});reject(bad,true);
 bad=bytes;bad.resize(79);reject(bad,false);
 bad=bytes;bad[40]=std::byte{2};bad.insert(bad.end()-32,bytes.begin()+48,bytes.end()-32);reject(bad,true); // duplicate seed record
 Partitions::Rows empty;assert(Partitions::Decode(Partitions::Encode(empty,key),key).empty());
 std::puts("FEX_PARTITIONS roundtrip-widths=64 wrong-key/checksum/extent/count/negative/trailing/duplicate=refused");
}
