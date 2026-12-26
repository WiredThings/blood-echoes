// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
// Storage only. The caller still admits the original receipt, library SHA,
// compile options and real Metal entry/factory. No compiler or GPU residency.
#import <Foundation/Foundation.h>
#include <CommonCrypto/CommonDigest.h>
#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <memory>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace Metal::LibraryContainer {
inline constexpr size_t HeaderSize=120,PackSize=40,RecordSize=104;
inline constexpr size_t MaxRecords=256*4096+4096,MaxPacks=4096,MaxIndex=128*1024*1024;
inline constexpr uint64_t MaxPack=1024ull*1024*1024;
using Hash=std::array<unsigned char,32>;
inline Hash Sha(const void* data,size_t size) {
    Hash out{};CC_SHA256(data,static_cast<CC_LONG>(size),out.data());return out;
}
inline bool Unhex(std::string_view text,Hash& out) {
    if(text.size()!=64)return false;
    for(size_t i=0;i<32;++i) {
        auto digit=[](char c)->int {return c>='0'&&c<='9'?c-'0':c>='a'&&c<='f'?c-'a'+10:-1;};
        const int a=digit(text[2*i]),b=digit(text[2*i+1]);if(a<0||b<0)return false;
        out[i]=static_cast<unsigned char>((a<<4)|b);
    }
    return true;
}
inline std::string Hex(const Hash& hash) {
    constexpr char digits[]="0123456789abcdef";std::string out;out.reserve(64);
    for(auto byte:hash){out+=digits[byte>>4];out+=digits[byte&15];}return out;
}
inline uint32_t U32(const unsigned char* p) {
    return uint32_t(p[0])|(uint32_t(p[1])<<8)|(uint32_t(p[2])<<16)|(uint32_t(p[3])<<24);
}
inline uint64_t U64(const unsigned char* p) {return U32(p)|(uint64_t(U32(p+4))<<32);}
inline Hash H32(const unsigned char* p) {Hash out;std::memcpy(out.data(),p,32);return out;}
inline bool Same(const struct stat& a,const struct stat& b) {
    return a.st_dev==b.st_dev&&a.st_ino==b.st_ino&&a.st_size==b.st_size&&
        a.st_uid==b.st_uid&&a.st_nlink==b.st_nlink&&a.st_mode==b.st_mode&&
        a.st_mtimespec.tv_sec==b.st_mtimespec.tv_sec&&a.st_mtimespec.tv_nsec==b.st_mtimespec.tv_nsec&&
        a.st_ctimespec.tv_sec==b.st_ctimespec.tv_sec&&a.st_ctimespec.tv_nsec==b.st_ctimespec.tv_nsec;
}
inline bool Regular(const struct stat& s,uint64_t limit) {
    return S_ISREG(s.st_mode)&&s.st_uid==getuid()&&s.st_nlink==1&&s.st_size>0&&uint64_t(s.st_size)<=limit;
}
struct File {
    int fd=-1;struct stat pin{};std::filesystem::path path;
    ~File(){if(fd>=0)close(fd);}
    bool Unchanged()const {
        struct stat a{},b{};return fstat(fd,&a)==0&&lstat(path.c_str(),&b)==0&&Same(pin,a)&&Same(a,b);
    }
};
inline std::shared_ptr<File> Open(const std::filesystem::path& path,uint64_t limit) {
    auto file=std::make_shared<File>();file->path=path;
    file->fd=open(path.c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(file->fd<0||fstat(file->fd,&file->pin)!=0||!Regular(file->pin,limit)||!file->Unchanged())return {};
    return file;
}
inline bool Read(const File& file,uint64_t offset,void* output,size_t bytes) {
    if(offset>uint64_t(file.pin.st_size)||bytes>uint64_t(file.pin.st_size)-offset)return false;
    size_t done=0;
    while(done<bytes) {
        auto n=pread(file.fd,static_cast<char*>(output)+done,bytes-done,static_cast<off_t>(offset+done));
        if(n<0&&errno==EINTR)continue;if(n<=0)return false;done+=n;
    }
    return true;
}
struct Pack {Hash name;uint64_t bytes;};
struct Index {
    std::shared_ptr<File> file;std::vector<unsigned char> raw;std::vector<Pack> packs;
    size_t records=0,start=0;struct stat root_pin{};
    const unsigned char* Row(size_t n)const{return raw.data()+start+n*RecordSize;}
};
inline std::shared_ptr<Index> Load(const std::filesystem::path& path,const Hash& cohort,const Hash& build) {
    auto file=Open(path,MaxIndex);if(!file||file->pin.st_size<HeaderSize)return {};
    auto index=std::make_shared<Index>();index->file=file;index->raw.resize(file->pin.st_size);
    if(!Read(*file,0,index->raw.data(),index->raw.size())||!file->Unchanged())return {};
    const auto* p=index->raw.data();const auto count=U32(p+80),packs=U32(p+84);
    if(std::memcmp(p,"BBMLPK1\0",8)||U32(p+8)!=1||U32(p+12)!=HeaderSize||
       H32(p+16)!=cohort||H32(p+48)!=build||count>MaxRecords||packs>MaxPacks||
       index->raw.size()!=HeaderSize+size_t(packs)*PackSize+size_t(count)*RecordSize)return {};
    // Header identity is part of the checksum; no native struct layout assumptions.
    CC_SHA256_CTX ctx;CC_SHA256_Init(&ctx);CC_SHA256_Update(&ctx,p,88);
    CC_SHA256_Update(&ctx,p+HeaderSize,static_cast<CC_LONG>(index->raw.size()-HeaderSize));
    Hash sum{};CC_SHA256_Final(sum.data(),&ctx);if(sum!=H32(p+88))return {};
    for(size_t i=0;i<packs;++i) {
        const auto* row=p+HeaderSize+i*PackSize;const auto size=U64(row+32);
        if(!size||size>MaxPack)return {};index->packs.push_back({H32(row),size});
    }
    index->records=count;index->start=HeaderSize+size_t(packs)*PackSize;
    Hash previous{};
    for(size_t i=0;i<count;++i) {
        const auto* row=index->Row(i);const auto key=H32(row);const auto slot=U32(row+32);
        const auto ro=U64(row+40),lo=U64(row+56);const auto rn=U32(row+48),ln=U32(row+64);
        if((i&&key<=previous)||slot>=packs||U32(row+36)||U32(row+52)||U32(row+68)||
            !rn||rn>16384||!ln||ln>32*1024*1024||ro%16||lo%16||lo<ro+rn||
            ro>index->packs[slot].bytes||rn>index->packs[slot].bytes-ro||
            lo>index->packs[slot].bytes||ln>index->packs[slot].bytes-lo)return {};
        previous=key;
    }
    return index;
}
struct Pair {NSData* receipt=nil;NSData* library=nil;explicit operator bool()const{return receipt&&library;}};
struct Cache {
    std::mutex mutex;
    // Bounded leases, no permanent mapping of mutable/truncatable files.
    std::vector<std::shared_ptr<Index>> indices;
    std::vector<std::shared_ptr<File>> files;
    size_t index_loads=0,pack_opens=0,range_reads=0;
};
inline Cache& State(){static Cache state;return state;}
inline Pair Lookup(const std::filesystem::path& folder,std::string_view cohort_text,
                   std::string_view build_text,std::string_view key_text) {
    Hash cohort,build,key;if(!Unhex(cohort_text,cohort)||!Unhex(build_text,build)||!Unhex(key_text,key))return {};
    const auto root=folder/"library-containers-v1"/std::string(build_text);
    struct stat dir{};if(lstat(root.c_str(),&dir)!=0||!S_ISDIR(dir.st_mode)||dir.st_uid!=getuid())return {};
    const auto path=root/"index.bin";auto& cache=State();
    std::unique_lock lock(cache.mutex);
    std::shared_ptr<Index> index;
    for(auto it=cache.indices.begin();it!=cache.indices.end();) {
        if((*it)->file->path==path) {
            if(H32((*it)->raw.data()+16)==cohort&&H32((*it)->raw.data()+48)==build&&
               (*it)->file->Unchanged()&&(*it)->root_pin.st_dev==dir.st_dev&&
               (*it)->root_pin.st_ino==dir.st_ino)index=*it;
            it=cache.indices.erase(it);
        }else ++it;
    }
    if(!index){
        std::error_code ec;if(std::filesystem::canonical(root,ec)!=root||ec)return {};
        index=Load(path,cohort,build);if(!index)return {};index->root_pin=dir;cache.index_loads++;
        std::fprintf(stderr,"Metal library container: index schema=1 records=%zu packs=%zu bytes=%zu\n",
                     index->records,index->packs.size(),index->raw.size());
    }
    cache.indices.push_back(index);if(cache.indices.size()>4)cache.indices.erase(cache.indices.begin());
    size_t low=0,high=index->records;
    while(low<high) {const auto mid=low+(high-low)/2;if(H32(index->Row(mid))<key)low=mid+1;else high=mid;}
    if(low==index->records||H32(index->Row(low))!=key)return {};
    const auto* row=index->Row(low);const auto slot=U32(row+32);const auto& pack=index->packs[slot];
    const auto pack_path=root/("library-pack-"+Hex(pack.name)+".bin");
    std::shared_ptr<File> file;
    for(auto it=cache.files.begin();it!=cache.files.end();) {
        if((*it)->path==pack_path) {
            if((*it)->Unchanged())file=*it;
            it=cache.files.erase(it);
        }else ++it;
    }
    if(!file){file=Open(pack_path,MaxPack);if(!file)return {};cache.pack_opens++;}
    if(uint64_t(file->pin.st_size)!=pack.bytes)return {};
    cache.files.push_back(file);if(cache.files.size()>16)cache.files.erase(cache.files.begin());
    const auto rn=U32(row+48),ln=U32(row+64);
    // Leases keep the immutable index snapshot and descriptor alive after LRU
    // eviction. Independent range reads/hash work need no global serialization.
    lock.unlock();
    NSMutableData* receipt=[NSMutableData dataWithLength:rn];
    NSMutableData* library=[NSMutableData dataWithLength:ln];
    if(!Read(*file,U64(row+40),receipt.mutableBytes,rn)||!Read(*file,U64(row+56),library.mutableBytes,ln)||
       !file->Unchanged()||Sha(receipt.bytes,rn)!=H32(row+72))return {};
    // The index is already an immutable checked snapshot. A later index commit
    // need not reject its still-valid slice; the pack itself is checked post-read.
    bool first=false;
    {std::lock_guard count(cache.mutex);cache.range_reads+=2;first=cache.range_reads==2;}
    if(first)std::fprintf(stderr,"Metal library container: first verified range read; original receipt admission follows\n");
    return {receipt,library};
}
} // namespace Metal::LibraryContainer

// An actual compiled marker, independent of launcher/UI/package revisions.
extern "C" __attribute__((used,visibility("default"))) inline int bb_metal_library_container_schema_v1() {
    return 1;
}
