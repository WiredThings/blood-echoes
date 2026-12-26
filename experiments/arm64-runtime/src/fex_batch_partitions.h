// SPDX-License-Identifier: MIT
#pragma once
#include "fex_disk_format.h"
#include <map>
namespace BbFexDisk::Partitions {
// Scheduling metadata only. Every positive partition still passes the ordinary
// producer/FXCC path. A negative partition is exactly one previously rejected
// request under the complete native identity; no compound rejection is reused.
using Rows=std::map<Digest,std::vector<uint8_t>>;
inline constexpr size_t MaxBytes=80+MaxShards*98;
inline size_t Count(std::span<const uint8_t> parts){
 Require(!parts.empty()&&parts.size()<=64,"FEX partition count");size_t total=0;
 for(auto p:parts){const auto n=p&127;Require(n&&n<=64&&(!(p&128)||n==1),"FEX partition width/negative leaf");total+=n;}
 Require(total<=64,"FEX partition extent");return total;
}
inline std::vector<std::byte> Encode(const Rows& rows,const Digest& key){
 Require(rows.size()<=MaxShards,"FEX partition records");std::vector<std::byte> out;
 const auto bytes=[&](const void*p,size_t n){auto first=static_cast<const std::byte*>(p);out.insert(out.end(),first,first+n);};
 bytes("BFXPART1",8);bytes(key.data(),32);uint64_t count=rows.size();
 for(unsigned i=0;i<8;++i)out.push_back(std::byte((count>>(8*i))&255));
 for(const auto&[seed,parts]:rows){const auto n=Count(parts);bytes(seed.data(),32);out.push_back(std::byte(n));out.push_back(std::byte(parts.size()));bytes(parts.data(),parts.size());}
 const auto sum=BbCpuCache::Hash(out);bytes(sum.data(),32);Require(out.size()<=MaxBytes,"FEX partition bytes");return out;
}
inline Rows Decode(std::span<const std::byte> raw,const Digest& key){
 Require(raw.size()>=80&&raw.size()<=MaxBytes&&!memcmp(raw.data(),"BFXPART1",8)&&!memcmp(raw.data()+8,key.data(),32),"FEX partition identity/size");
 const auto sum=BbCpuCache::Hash(raw.first(raw.size()-32));Require(!memcmp(sum.data(),raw.data()+raw.size()-32,32),"FEX partition checksum");
 uint64_t count=0;for(unsigned i=0;i<8;++i)count|=uint64_t(std::to_integer<unsigned>(raw[40+i]))<<(8*i);
 Require(count<=MaxShards,"FEX partition record budget");Rows rows;size_t at=48;
 for(uint64_t i=0;i<count;++i){
  Require(at<=raw.size()-32&&raw.size()-32-at>=34,"FEX partition truncated");Digest seed{};memcpy(seed.data(),raw.data()+at,32);at+=32;
  const auto n=std::to_integer<unsigned>(raw[at++]),parts=std::to_integer<unsigned>(raw[at++]);Require(parts&&parts<=64&&parts<=raw.size()-32-at,"FEX partition shape");
  std::vector<uint8_t> values(parts);memcpy(values.data(),raw.data()+at,parts);at+=parts;Require(Count(values)==n&&rows.emplace(seed,std::move(values)).second,"FEX partition extent/duplicate");
 }
 Require(at+32==raw.size(),"FEX partition trailing data");return rows;
}
}
