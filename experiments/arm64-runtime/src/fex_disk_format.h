// SPDX-License-Identifier: MIT
// Bounded, content-identified metadata. ARM payloads retain their original FXCC
// bytes, loose or in indexed storage; this directory embeds no process addresses
// or game bytes.
#pragma once
#include "bb_cpu_cache_identity.h"
#include <vector>
#include <string>
#include <stdexcept>
#include <limits>
namespace BbFexDisk {
using Digest=BbCpuCache::Digest;
inline void Require(bool b,const char* text){if(!b)throw std::runtime_error(text);}
struct Shard {uint64_t file_bytes,code_bytes;Digest hash,seeds;uint64_t catalog_bytes{};Digest catalog_hash{};uint64_t catalog_root_bytes{};};
// In-memory routes only. The directory on disk still stores two LE64
// words. Reject high bits before conversion, including in producer calls.
struct Entry {
 uint32_t guest{},shard{};
 Entry()=default;
 Entry(uint64_t address,uint64_t slot){
  Require(address<=UINT32_MAX&&slot<=UINT32_MAX,"FEX route representation overflow");
  guest=static_cast<uint32_t>(address);shard=static_cast<uint32_t>(slot);
 }
};
static_assert(sizeof(Entry)==8);

struct Page {uint64_t guest,bytes;Digest hash;};
struct Directory {uint64_t image_bytes{};Digest key{};std::vector<Shard> shards;std::vector<Entry> entries;std::vector<Page> pages;};
inline constexpr size_t MaxEntries=4000000,MaxShards=65536,MaxPages=131072,MaxDirectoryBytes=96u<<20;
// Coarse boundaries in the already validated, immutable route array.
// At most 8193 offsets for a 512 MiB image. No executable state is cached.
class RouteBuckets {
 static constexpr unsigned Shift=16;
 std::vector<uint32_t> offsets;
public:
 void Build(const Directory& directory){
  Require(directory.image_bytes<=512ull<<20&&directory.entries.size()<=MaxEntries,"FEX bucket bounds");
  const size_t count=(directory.image_bytes+((1u<<Shift)-1))>>Shift;
  offsets.resize(count+1);
  auto cursor=directory.entries.cbegin();
  for(size_t i=0;i<count;++i){
   cursor=std::lower_bound(cursor,directory.entries.cend(),i<<Shift,
                            [](const Entry& e,size_t address){return e.guest<address;});
   offsets[i]=static_cast<uint32_t>(cursor-directory.entries.cbegin());
  }
  offsets[count]=static_cast<uint32_t>(directory.entries.size());
 }
 size_t Bytes() const{return offsets.capacity()*sizeof(uint32_t);}
 const Entry* Find(const Directory& directory,uint64_t address) const{
  if(address>=directory.image_bytes)return nullptr;
  const auto index=address>>Shift;
  if(index+1>=offsets.size())return nullptr;
  const auto begin=directory.entries.cbegin()+offsets[index];
  const auto end=directory.entries.cbegin()+offsets[index+1];
  const auto found=std::lower_bound(begin,end,address,
    [](const Entry& e,uint64_t a){return e.guest<a;});
  return found!=end&&found->guest==address?&*found:nullptr;
 }
};
inline std::vector<std::byte> Encode(const Directory& d){
 Require(d.image_bytes&&d.image_bytes<=512ull<<20&&d.shards.size()<=MaxShards&&d.entries.size()<=MaxEntries&&d.pages.size()<=MaxPages,"FEX directory budget");
 const auto total=104+128*d.shards.size()+16*d.entries.size()+48*d.pages.size();Require(total<=MaxDirectoryBytes,"FEX directory byte budget");
 std::vector<std::byte> out;out.reserve(total);auto bytes=[&](const void* p,size_t n){auto b=static_cast<const std::byte*>(p);out.insert(out.end(),b,b+n);};
 auto word=[&](uint64_t n){for(unsigned i=0;i<8;++i)out.push_back(std::byte((n>>(i*8))&255));};
 bytes("BFXDIR03",8);word(d.image_bytes);bytes(d.key.data(),32);word(d.shards.size());word(d.entries.size());word(d.pages.size());
 for(auto& r:d.shards){word(r.file_bytes);word(r.code_bytes);bytes(r.hash.data(),32);bytes(r.seeds.data(),32);word(r.catalog_bytes);bytes(r.catalog_hash.data(),32);word(r.catalog_root_bytes);}
 for(auto& r:d.entries){word(r.guest);word(r.shard);}
 for(auto& r:d.pages){word(r.guest);word(r.bytes);bytes(r.hash.data(),32);}
 const auto sum=BbCpuCache::Hash(out);bytes(sum.data(),32);return out;
}
inline Directory Decode(std::span<const std::byte> raw,const Digest& key,uint64_t image){
 Require(raw.size()>=104&&raw.size()<=MaxDirectoryBytes,"FEX directory size");
 const bool v3=!memcmp(raw.data(),"BFXDIR03",8),v2=v3||!memcmp(raw.data(),"BFXDIR02",8);Require(v2||!memcmp(raw.data(),"BFXDIR01",8),"FEX directory format");
 auto sum=BbCpuCache::Hash(raw.first(raw.size()-32));Require(!memcmp(sum.data(),raw.data()+raw.size()-32,32),"FEX directory checksum");
 size_t at=8;auto word=[&](){Require(at<=raw.size()&&raw.size()-at>=8,"FEX directory truncated");uint64_t n=0;for(unsigned i=0;i<8;++i)n|=uint64_t(std::to_integer<unsigned>(raw[at++]))<<(8*i);return n;};
 auto digest=[&](){Require(at<=raw.size()&&raw.size()-at>=32,"FEX digest truncated");Digest d{};memcpy(d.data(),raw.data()+at,32);at+=32;return d;};
 Directory d;d.image_bytes=word();d.key=digest();Require(d.image_bytes==image&&image&&image<=512ull<<20&&d.key==key,"FEX directory incompatible input");
 const auto shards=word(),entries=word(),pages=word();Require(shards<=MaxShards&&entries<=MaxEntries&&pages<=MaxPages&&104+(v3?128:v2?120:80)*shards+16*entries+48*pages==raw.size(),"FEX directory shape/budget");
 d.shards.reserve(shards);d.entries.reserve(entries);d.pages.reserve(pages);
 for(uint64_t i=0;i<shards;++i){Shard s{word(),word(),digest(),digest()};if(v2){s.catalog_bytes=word();s.catalog_hash=digest();if(v3)s.catalog_root_bytes=word();}Require((!s.file_bytes&&!s.code_bytes)||(s.file_bytes>BbCpuCache::PrefixBytes&&s.file_bytes<=BbCpuCache::PrefixBytes+(16u<<20)&&s.code_bytes&&s.code_bytes<=16u<<20&&s.code_bytes%4096==0),"FEX shard bounds");Require(s.catalog_bytes<=16u<<20&&(!s.catalog_bytes||s.file_bytes),"FEX unit catalog budget");Require(!s.catalog_root_bytes||(s.catalog_root_bytes>=148&&s.catalog_root_bytes<=s.catalog_bytes),"FEX catalog root bounds");d.shards.push_back(s);}
 for(uint64_t i=0;i<entries;++i){Entry e{word(),word()};Require(e.guest<image&&e.shard<shards&&d.shards[e.shard].file_bytes&&(!i||e.guest>d.entries.back().guest),"FEX entry order/range");d.entries.push_back(e);}
 for(uint64_t i=0;i<pages;++i){Page p{word(),word(),digest()};Require(p.guest%4096==0&&p.bytes&&p.bytes<=4096&&p.guest<image&&p.bytes<=image-p.guest&&(!i||p.guest>d.pages.back().guest),"FEX page order/range");d.pages.push_back(p);}
 Require(at+32==raw.size(),"FEX directory trailing data");return d;
}
inline std::string Filename(size_t shard){return "shard-"+std::to_string(shard)+".becc";}
inline std::string ShardFilename(const Digest& digest,bool catalog){
 constexpr char hex[]="0123456789abcdef";
 std::string text;
 text.reserve(12+2*digest.size()+9);
 text.append(catalog?"units-shard-":"shard-");
 for(auto b:digest){text.push_back(hex[b>>4]);text.push_back(hex[b&15]);}
 text.append(catalog?".becc.bin":".becc");
 return text;
}
inline std::string Filename(const Digest& seeds){return ShardFilename(seeds,false);}
}
