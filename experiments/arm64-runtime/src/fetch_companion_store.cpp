// SPDX-License-Identifier: GPL-2.0-or-later
#include "fetch_companion_store.h"
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <map>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>
namespace BbFetchCompanion {namespace {
using namespace BbFetchStore;
constexpr size_t HeaderBytes=56;
void Need(bool b,const char*m){RequireSnapshot(b,m);}
bool Nonzero(const Digest&d){return std::any_of(d.begin(),d.end(),[](auto n){return n!=0;});}
void SourceValid(const SourceRequirement&s){Need(Nonzero(s.game)&&Nonzero(s.compiler)&&Nonzero(s.abi)&&s.allows,"explicit complete companion source required");}
bool Hex(std::string_view s){return s.size()==64&&std::all_of(s.begin(),s.end(),[](char c){return(c>='0'&&c<='9')||(c>='a'&&c<='f');});}
struct Fd {int n=-1;explicit Fd(int fd=-1):n(fd){}~Fd(){if(n>=0)close(n);}Fd(const Fd&)=delete;int Release(){return std::exchange(n,-1);}};
bool Owned(const struct stat&s,bool dir){return(dir?S_ISDIR(s.st_mode):S_ISREG(s.st_mode))&&s.st_uid==getuid()&&(s.st_mode&0777)==(dir?0700:0600)&&(dir||s.st_nlink==1);}
struct Sink {
 size_t bytes{};virtual~Sink()=default;virtual void Raw(std::span<const std::byte>)=0;
 void Put(std::span<const std::byte>b){Need(b.size()<=MaxItemBytes-bytes,"compound wire byte budget");bytes+=b.size();Raw(b);}
 void U8(uint8_t n){std::byte b{n};Put({&b,1});}void U32(uint32_t n){std::array<std::byte,4>b;for(unsigned i=0;i<4;++i)b[i]=std::byte(n>>(8*i));Put(b);}void U64(uint64_t n){std::array<std::byte,8>b;for(unsigned i=0;i<8;++i)b[i]=std::byte(n>>(8*i));Put(b);}
 template<class A>void Array(const A&a){Put(std::as_bytes(std::span(a)));}
 void Words(std::span<const uint32_t>w){U32(w.size());Put(std::as_bytes(w));}
};
struct CountSink:Sink {void Raw(std::span<const std::byte>)override{}};
struct MemorySink:Sink {std::vector<std::byte>b;void Raw(std::span<const std::byte>v)override{b.insert(b.end(),v.begin(),v.end());}};
struct FileSink:Sink {int fd;CC_SHA256_CTX hash;explicit FileSink(int f):fd(f){CC_SHA256_Init(&hash);}void Raw(std::span<const std::byte>b)override{CC_SHA256_Update(&hash,b.data(),b.size());size_t at=0;while(at<b.size()){auto n=write(fd,b.data()+at,b.size()-at);if(n<0&&errno==EINTR)continue;Need(n>0,"compound pending write");at+=n;}}Digest Finish(){Digest d;CC_SHA256_Final(d.data(),&hash);return d;}};
struct Input {
 size_t bytes{},limit{},extra{};explicit Input(size_t max,size_t external=0):limit(max),extra(external){}virtual~Input()=default;virtual void Raw(std::span<std::byte>)=0;
 virtual void Finish(){}
 void Get(std::span<std::byte>b){Need(bytes<=limit&&b.size()<=limit-bytes,"compound field span");bytes+=b.size();Raw(b);}uint8_t U8(){std::byte b;Get({&b,1});return std::to_integer<uint8_t>(b);}uint32_t U32(){uint32_t n=0;for(unsigned i=0;i<4;++i)n|=uint32_t(U8())<<(8*i);return n;}uint64_t U64(){uint64_t n=0;for(unsigned i=0;i<8;++i)n|=uint64_t(U8())<<(8*i);return n;}
 template<class A>void Array(A&a){Get(std::as_writable_bytes(std::span(a)));}
 size_t variable{};void Charge(size_t n){constexpr size_t fixed=sizeof(Companion)+IoReserveBytes+BbFetchCapture::MaxStageBytes+32*(sizeof(Shader::Gcn::VertexAttribute)+sizeof(Shader::CompileSnapshot::RegisterRead)+sizeof(Attribute)+sizeof(RegisterRead));Need(extra<=MaxItemBytes-fixed&&variable<=MaxItemBytes-fixed-extra&&n<=MaxItemBytes-fixed-extra-variable,"decoded companion allocation budget");variable+=n;}
 std::vector<uint32_t>Words(size_t minimum,size_t maximum,size_t modulus=1){auto n=U32();Need(n>=minimum&&n<=maximum&&n%modulus==0&&size_t(n)<=((limit-bytes)/4),"compound word vector extent");Charge(size_t(n)*4);std::vector<uint32_t>w(n);Get(std::as_writable_bytes(std::span(w)));return w;}
 std::vector<std::byte>Small(size_t max){auto n=U32();Need(n<=max&&n<=limit-bytes,"compound bounded field");std::vector<std::byte>b(n);Get(b);return b;}
};
struct MemoryInput:Input {std::span<const std::byte>b;MemoryInput(std::span<const std::byte>v,size_t ext):Input(v.size(),ext),b(v){}void Raw(std::span<std::byte>out)override{std::memcpy(out.data(),b.data()+bytes-out.size(),out.size());}};
void Fully(int fd,std::span<std::byte>b){size_t at=0;while(at<b.size()){auto n=read(fd,b.data()+at,b.size()-at);if(n<0&&errno==EINTR)continue;Need(n>0,"compound bounded read");at+=n;}}
struct FileInput:Input {
 int fd;
 Digest expected;
 CC_SHA256_CTX hash;
 std::array<std::byte,64*1024> buffer;
 size_t unread,cursor{},available{};
 FileInput(int f,size_t n,const Digest& digest):Input(n),fd(f),expected(digest),unread(n){CC_SHA256_Init(&hash);}
 void Raw(std::span<std::byte> out)override{
  while(!out.empty()){
   if(cursor==available){
    available=std::min(unread,buffer.size());
    Need(available>0,"compound payload exhausted");
    auto chunk=std::span(buffer).first(available);
    Fully(fd,chunk);
    CC_SHA256_Update(&hash,chunk.data(),chunk.size());
    unread-=available;
    cursor=0;
   }
   const auto count=std::min(out.size(),available-cursor);
   std::memcpy(out.data(),buffer.data()+cursor,count);
   cursor+=count;
   out=out.subspan(count);
  }
 }
 void Finish()override{
  Need(unread==0&&cursor==available,"compound incomplete payload");
  Digest actual;
  CC_SHA256_Final(actual.data(),&hash);
  Need(actual==expected,"compound payload digest mismatch");
 }
};
void Payload(Sink&w,const Companion&c){
 const auto&e=c.record.expected.environment;for(auto*d:{&e.game,&e.compiler,&e.abi,&e.compile_inputs})w.Array(*d);w.Array(CanonicalProfile(c.input.profile));w.U64(c.input.hash);w.U32(uint32_t(c.input.hw_stage));w.U32(uint32_t(c.input.sw_stage));for(auto n:{c.input.start.unified,c.input.start.buffer,c.input.start.user_data})w.U32(n);w.U64(c.input.program_base);
 for(auto*r:{&c.input.runtime,&c.runtime_after}){auto b=BbFetchCapture::CanonicalRuntime(*r);w.U32(b.size());w.Put(b);}w.Array(c.bb_environment);for(auto n:c.masks)w.U64(n);
 w.Words(c.input.code);w.Words(c.input.user_data);w.Words(c.input.flat);w.Words(c.input.walker);w.Words(c.observed_spirv);
 const auto&f=*c.input.fetch;w.U32(f.size);w.U8(uint8_t(f.vertex_offset_sgpr));w.U8(uint8_t(f.instance_offset_sgpr));w.U32(f.attributes.size());for(auto&a:f.attributes)w.Array(std::array<uint8_t,9>{a.semantic,a.dest_vgpr,a.num_elements,a.sgpr_base,a.dword_offset,a.instance_data,a.inst_offset,a.data_format,a.num_format});
 w.U32(c.input.register_reads.size());for(auto&r:c.input.register_reads){w.U32(r.pointer_index);w.U32(r.dword_offset);std::array<uint32_t,4>words;std::memcpy(words.data(),&r.buffer,16);w.Array(words);}
 const auto record=BbFetchStore::Encode(c.record);w.U32(record.size());w.Put(record);
 w.U8(bool(c.association));if(c.association){const auto&a=*c.association;w.U64(a.program_hash);w.U64(a.permutation);w.U64(a.permutation_hash);w.U32(a.hardware_stage);w.U32(a.logical_stage);w.U32(a.reference_origin);w.U32(a.canonical_spec.size());w.Put(a.canonical_spec);}
}
void SpvValid(const Companion&c){const auto&w=c.observed_spirv;Need(w.size()>=5&&w[0]==0x07230203&&w[1]>=0x10000&&w[1]<=c.input.profile.supported_spirv&&w[3]>0&&w[3]<=0x1000000&&w[4]==0,"actual SPIR-V header/domain");}
void WalkerValid(const Shader::CompileSnapshot&s){
 Need(s.flat.size()>=16&&std::equal(s.user_data.begin(),s.user_data.end(),s.flat.begin()),"owned flat userdata prefix mismatch");
 if(s.walker.empty()){Need(s.flat.size()==16,"flat extension without portable walker");return;}
 unsigned pointers=0,values=0;size_t copies=0;bool ended=false;std::vector<uint64_t>seen((s.flat.size()+63)/64);
 for(size_t at=0;at<s.walker.size();at+=3){auto op=s.walker[at],a=s.walker[at+1],b=s.walker[at+2];Need(op<=20&&!ended,"portable data-only walker opcode");
  if(op==0){Need(!a&&!b&&pointers==0&&at+3==s.walker.size(),"portable walker end");ended=true;}
  else if(op==1||op==2){Need(pointers<64&&!b&&(op==1||!a),"portable pointer stack");if(!pointers&&op==1)Need(a<=14,"portable root pointer span");++pointers;}
  else if(op==3){Need(pointers&&!a&&!b,"portable pop");--pointers;}
  else if(op==4||op==5){Need(pointers&&b>=16&&b<s.flat.size()&&(op==4||!a),"portable flat copy destination");auto mask=uint64_t(1)<<(b%64);Need(!(seen[b/64]&mask),"portable flat overwrite");seen[b/64]|=mask;++copies;}
  else if(op==6){Need(a<s.flat.size()&&!b,"portable AccFlat span");}
  else if(op==7)Need(!b,"portable immediate reserved operand");
  else if(op==8){Need(!a&&!b&&values<64,"portable value stack");++values;}
  else if(op==19)Need(!a&&!b,"portable not operands");
  else{auto required=op==20?2u:1u;Need(!a&&!b&&values>=required,"portable value pop");values-=required;}
 }
 Need(ended&&values==0&&copies==s.flat.size()-16,"portable walker coverage/stack");
}
Record Provisional(const Shader::CompileSnapshot&s,const Environment&e){Record r;r.expected=DescribeSnapshot(s,e);std::map<std::pair<uint32_t,uint32_t>,RegisterRead>reads;for(auto&a:s.register_reads){RegisterRead out;out.pointer_index=a.pointer_index;out.dword_offset=a.dword_offset;std::memcpy(out.words.data(),&a.buffer,16);auto[it,inserted]=reads.emplace(std::pair{a.pointer_index,a.dword_offset},out);Need(inserted||it->second==out,"conflicting actual reads");}for(auto&[key,v]:reads)r.reads.push_back(v);r.expected.register_reads_sha256=ReadsDigest(r.reads);return r;}
Companion ReadPayload(Input&r,const SourceRequirement&source){
 SourceValid(source);Companion c;Environment e;for(auto*d:{&e.game,&e.compiler,&e.abi,&e.compile_inputs})r.Array(*d);Need(e.game==source.game&&e.compiler==source.compiler&&e.abi==source.abi&&Nonzero(e.compile_inputs),"companion source identity mismatch");std::array<uint8_t,ProfileBytes>profile;r.Array(profile);Need(profile==source.profile,"companion current Profile mismatch");c.input.profile=BbFetchCapture::DecodeProfile(profile);
 c.input.hash=r.U64();auto hw=r.U32(),sw=r.U32();Need((hw==1||hw==3||hw==5)&&sw==3,"companion stage");c.input.hw_stage=Shader::HwStage(hw);c.input.sw_stage=Shader::SwStage(sw);c.input.start.unified=r.U32();c.input.start.buffer=r.U32();c.input.start.user_data=r.U32();c.input.program_base=r.U64();
 c.input.runtime=BbFetchCapture::DecodeRuntime(r.Small(256));c.runtime_after=BbFetchCapture::DecodeRuntime(r.Small(256));r.Array(c.bb_environment);for(auto&n:c.masks)n=r.U64();
 c.input.code=r.Words(1,Shader::CompileSnapshot::MaxCodeBytes/4);Need(c.input.code[0]==0xBEEB03FF,"verified fixed-game code prefix");Need(source.allows(source.context,c.input.hash,hw,WordDigest(c.input.code),c.input.code.size()*4),"unverified static code identity");
 c.input.user_data=r.Words(16,16);c.input.flat=r.Words(16,Shader::CompileSnapshot::MaxFlatBytes/4);c.input.flat_dwords=c.input.flat.size();c.input.walker=r.Words(0,Shader::CompileSnapshot::MaxWalkerBytes/4,3);c.observed_spirv=r.Words(5,MaxItemBytes/4);
 c.input.fetch.emplace();auto&f=*c.input.fetch;f.size=r.U32();f.vertex_offset_sgpr=int8_t(r.U8());f.instance_offset_sgpr=int8_t(r.U8());auto n=r.U32();Need(n&&n<=MaxAttributes,"companion fetch count");f.attributes.resize(n);for(auto&a:f.attributes){a.semantic=r.U8();a.dest_vgpr=r.U8();a.num_elements=r.U8();a.sgpr_base=r.U8();a.dword_offset=r.U8();a.instance_data=r.U8();a.inst_offset=r.U8();a.data_format=r.U8();a.num_format=r.U8();}
 n=r.U32();Need(n&&n<=MaxAttributes,"companion raw read count");c.input.register_reads.resize(n);for(auto&read:c.input.register_reads){read.pointer_index=r.U32();read.dword_offset=r.U32();std::array<uint32_t,4>words;r.Array(words);std::memcpy(&read.buffer,words.data(),16);}
 auto raw=r.Small(MaxRecordBytes);auto generated=FromSnapshot(c.input,e);c.record=BbFetchStore::Decode(raw,generated.expected);Need(c.record==generated,"compound raw Record and Snapshot differ");if(r.U8()){c.association.emplace();auto&a=*c.association;a.program_hash=r.U64();a.permutation=r.U64();a.permutation_hash=r.U64();a.hardware_stage=r.U32();a.logical_stage=r.U32();a.reference_origin=r.U32();a.canonical_spec=r.Small(BbFetchCapture::MaxStageBytes);}
 Need(r.bytes==r.limit,"compound trailing payload");r.Finish();Validate(c,source);Need(MemoryBytes(c)+r.extra<=MaxItemBytes,"compound decoder combined memory bound");return c;
}
std::array<std::byte,HeaderBytes>Header(size_t length,const Digest&sha){MemorySink w;for(char c:std::string_view("BEFCOMP1"))w.U8(c);w.U32(1);w.U32(0);w.U64(length);w.Array(sha);Need(w.b.size()==HeaderBytes,"compound header size");std::array<std::byte,HeaderBytes>b;std::copy(w.b.begin(),w.b.end(),b.begin());return b;}
std::pair<size_t,Digest>ReadHeader(std::span<const std::byte>b,size_t file_bytes){Need(b.size()==HeaderBytes&&file_bytes<=MaxItemBytes,"compound file bound");MemoryInput r(b,0);for(char c:std::string_view("BEFCOMP1"))Need(r.U8()==uint8_t(c),"compound magic");Need(r.U32()==1&&r.U32()==0,"compound version/flags");auto n=r.U64();Digest sha;r.Array(sha);Need(n==file_bytes-HeaderBytes&&n>0&&Nonzero(sha),"compound payload length");return{n,sha};}
struct stat FileShape(int fd){struct stat st{};Need(fstat(fd,&st)==0&&Owned(st,false)&&st.st_size>=HeaderBytes&&uint64_t(st.st_size)<=MaxItemBytes,"owned bounded compound file");return st;}
void Stable(const struct stat&a,const struct stat&b){
 Need(a.st_dev==b.st_dev&&a.st_ino==b.st_ino&&a.st_size==b.st_size&&
      a.st_mtimespec.tv_sec==b.st_mtimespec.tv_sec&&a.st_mtimespec.tv_nsec==b.st_mtimespec.tv_nsec&&
      a.st_ctimespec.tv_sec==b.st_ctimespec.tv_sec&&a.st_ctimespec.tv_nsec==b.st_ctimespec.tv_nsec,
      "compound changed during read");
}
std::pair<size_t,Digest>ReadFileHeader(int fd,size_t size){std::array<std::byte,HeaderBytes>h;Fully(fd,h);return ReadHeader(h,size);}
std::pair<size_t,Digest>CheckFile(int fd){auto before=FileShape(fd);Need(lseek(fd,0,SEEK_SET)==0,"compound seek header");auto[payload,expected]=ReadFileHeader(fd,before.st_size);CC_SHA256_CTX hash;CC_SHA256_Init(&hash);std::array<std::byte,65536>chunk;size_t left=payload;while(left){auto n=std::min(left,chunk.size());Fully(fd,std::span(chunk).first(n));CC_SHA256_Update(&hash,chunk.data(),n);left-=n;}Digest actual;CC_SHA256_Final(actual.data(),&hash);Need(actual==expected,"compound payload digest mismatch");Stable(before,FileShape(fd));return{payload,expected};}
Fd Lock(int dir){Fd fd(openat(dir,".lock",O_CREAT|O_RDWR|O_NOFOLLOW|O_CLOEXEC,0600));struct stat st{};Need(fd.n>=0&&fstat(fd.n,&st)==0&&Owned(st,false),"compound owned lock");Need(flock(fd.n,LOCK_EX|LOCK_NB)==0,"compound store busy");return Fd(fd.Release());}
void Budget(int dir,Limits limits,size_t next){int scan=openat(dir,".",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);Need(scan>=0,"compound budget directory");DIR*d=fdopendir(scan);if(!d){close(scan);throw std::runtime_error("compound budget stream");}size_t total=0,files=0;bool ok=true;errno=0;while(auto*ent=readdir(d)){std::string name=ent->d_name;if(name=="."||name==".."||name==".lock")continue;struct stat st{};if(++files>limits.files||fstatat(dir,name.c_str(),&st,AT_SYMLINK_NOFOLLOW)||!Owned(st,false)||st.st_size<0||uint64_t(st.st_size)>MaxItemBytes||size_t(st.st_size)>limits.bytes-total){ok=false;break;}total+=st.st_size;}if(errno)ok=false;closedir(d);Need(ok&&files<limits.files&&next<=limits.bytes-total,"compound store budget exhausted; no eviction");}
}
size_t MemoryBytes(const Companion&c){
 const auto&s=c.input;Need(!HasSemanticProjection(s)&&!s.tess&&s.gs_copy.capacity()==0&&s.fetch,"raw complete companion only");
 Need(s.code.capacity()<=Shader::CompileSnapshot::MaxCodeBytes/4&&s.user_data.capacity()<=16&&s.flat.capacity()<=Shader::CompileSnapshot::MaxFlatBytes/4&&s.walker.capacity()<=Shader::CompileSnapshot::MaxWalkerBytes/4&&s.fetch->attributes.capacity()<=32&&s.register_reads.capacity()<=32&&c.record.expected.attributes.capacity()<=32&&c.record.reads.capacity()<=32&&c.observed_spirv.capacity()<=MaxItemBytes/4,"compound vector capacity bounds");
 const size_t n=sizeof(c)+(s.code.capacity()+s.user_data.capacity()+s.flat.capacity()+s.walker.capacity()+c.observed_spirv.capacity())*4+s.fetch->attributes.capacity()*sizeof(Shader::Gcn::VertexAttribute)+s.register_reads.capacity()*sizeof(Shader::CompileSnapshot::RegisterRead)+c.record.expected.attributes.capacity()*sizeof(Attribute)+c.record.reads.capacity()*sizeof(RegisterRead)+IoReserveBytes+(c.association?c.association->canonical_spec.capacity():0);Need(n<=MaxItemBytes,"compound owned Snapshot+SPV memory budget");return n;
}
bool FitsCounts(size_t code,size_t flat,size_t walker,size_t spv)noexcept{if(!code||code>Shader::CompileSnapshot::MaxCodeBytes/4||flat<16||flat>Shader::CompileSnapshot::MaxFlatBytes/4||walker>Shader::CompileSnapshot::MaxWalkerBytes/4||walker%3||spv<5||spv>MaxItemBytes/4)return false;constexpr size_t fixed=sizeof(Companion)+IoReserveBytes+BbFetchCapture::MaxStageBytes+32*(sizeof(Shader::Gcn::VertexAttribute)+sizeof(Shader::CompileSnapshot::RegisterRead)+sizeof(Attribute)+sizeof(RegisterRead));return(code+16+flat+walker+spv)*4<=MaxItemBytes-fixed;}
Companion Make(Shader::CompileSnapshot&&input,const Shader::RuntimeInfo&after,const Digest&bb,const std::array<uint64_t,2>&masks,const SourceRequirement&source,std::span<const uint32_t>spv){Need(FitsCounts(input.code.size(),input.flat.size(),input.walker.size(),spv.size()),"complete companion preflight budget");return MakeOwnedSpirv(std::move(input),after,bb,masks,source,std::vector<uint32_t>(spv.begin(),spv.end()));}
Companion MakeOwnedSpirv(Shader::CompileSnapshot&&input,const Shader::RuntimeInfo&after,const Digest&bb,const std::array<uint64_t,2>&masks,const SourceRequirement&source,std::vector<uint32_t>&&spv){
 SourceValid(source);Need(FitsCounts(input.code.size(),input.flat.size(),input.walker.size(),spv.size()),"complete companion preflight budget");Companion c;c.input=std::move(input);c.runtime_after=after;c.bb_environment=bb;c.masks=masks;Environment e{source.game,source.compiler,source.abi,{}};auto facts=Provisional(c.input,e);e.compile_inputs=BbFetchCapture::CompleteCanonicalInputs(c.input,facts,after,bb,masks);c.record=FromSnapshot(c.input,e);c.observed_spirv=std::move(spv);Validate(c,source);return c;
}
void Validate(const Companion&c,const SourceRequirement&source){SourceValid(source);MemoryBytes(c);Need(!source.require_association||c.association.has_value(),"actual runtime stage association required");if(c.association){auto&a=*c.association;Need(a.permutation_hash==HashCombine(a.program_hash,a.permutation)&&a.program_hash==c.input.hash&&a.hardware_stage==uint32_t(c.input.hw_stage)&&a.logical_stage==uint32_t(c.input.sw_stage)&&(a.reference_origin==1||a.reference_origin==2),"actual stage association identity");auto spec=BbFetchCapture::DecodeStage(a.canonical_spec);Need(spec.start==c.input.start&&spec.fetch_shader_data==c.input.fetch,"actual stage association owned input mismatch");}Need(Nonzero(c.bb_environment),"absent BB compile environment");const auto&s=c.input;Need(!s.code.empty()&&s.code[0]==0xBEEB03FF,"fixed-game companion code prefix");Need(s.hw_stage==c.runtime_after.hw_stage&&s.sw_stage==c.runtime_after.sw_stage,"before/after runtime stage mismatch");auto expected=FromSnapshot(s,c.record.expected.environment);Need(expected==c.record,"companion Record not derived from owned Snapshot");const auto&e=c.record.expected.environment;Need(e.game==source.game&&e.compiler==source.compiler&&e.abi==source.abi&&CanonicalProfile(s.profile)==source.profile,"companion exact source/Profile identity");Need(source.allows(source.context,s.hash,uint32_t(s.hw_stage),expected.expected.code_sha256,s.code.size()*4),"companion code not in trusted registry");Need(BbFetchCapture::CompleteCanonicalInputs(s,c.record,c.runtime_after,c.bb_environment,c.masks)==e.compile_inputs,"companion canonical input identity mismatch");
 for(auto*r:{&s.runtime,&c.runtime_after}){auto raw=BbFetchCapture::CanonicalRuntime(*r);(void)BbFetchCapture::DecodeRuntime(raw);}WalkerValid(s);SpvValid(c);CountSink count;Payload(count,c);Need(count.bytes<=MaxItemBytes-HeaderBytes,"compound encoded byte bound");}
std::string Key(const Companion&c){std::string identity="BE-FETCH-COMPANION-1:"+BbFetchStore::Key(c.record.expected);if(c.association){auto stage=BbCpuCache::Hash(c.association->canonical_spec);for(auto n:stage)identity+=char(n);for(auto value:{c.association->permutation,c.association->permutation_hash,uint64_t(c.association->reference_origin)})for(unsigned i=0;i<8;++i)identity+=char(value>>(8*i));}const auto spv=WordDigest(c.observed_spirv);for(auto n:spv)identity+=char(n);auto hash=BbCpuCache::Hash(std::as_bytes(std::span(identity)));constexpr char hex[]="0123456789abcdef";std::string key;for(auto n:hash){key+=hex[n>>4];key+=hex[n&15];}return key;}
std::vector<std::byte>Encode(const Companion&c,const SourceRequirement&s){Validate(c,s);CountSink count;Payload(count,c);Need(MemoryBytes(c)+2*(count.bytes+HeaderBytes)<=MaxItemBytes,"memory codec combined allocation budget");MemorySink body;body.b.reserve(count.bytes);Payload(body,c);auto h=Header(body.b.size(),BbCpuCache::Hash(body.b));std::vector<std::byte>out;out.reserve(h.size()+body.b.size());out.insert(out.end(),h.begin(),h.end());out.insert(out.end(),body.b.begin(),body.b.end());return out;}
Companion Decode(std::span<const std::byte>b,const SourceRequirement&s){Need(b.size()>=HeaderBytes,"compound header truncated");auto[n,sha]=ReadHeader(b.first(HeaderBytes),b.size());auto payload=b.subspan(HeaderBytes);Need(BbCpuCache::Hash(payload)==sha,"compound bytes digest mismatch");MemoryInput r(payload,b.size());return ReadPayload(r,s);}
Store::~Store(){if(directory>=0)close(directory);}Store::Store(Store&&s)noexcept:directory(std::exchange(s.directory,-1)),limits(s.limits){}Store&Store::operator=(Store&&s)noexcept{if(this!=&s){if(directory>=0)close(directory);directory=std::exchange(s.directory,-1);limits=s.limits;}return*this;}
std::optional<Store>Store::Open(const std::filesystem::path&root,Limits limits,std::string&error)noexcept{try{error.clear();Need(limits.bytes&&limits.bytes<=MaxStoreBytes&&limits.files&&limits.files<=MaxFiles,"compound store limit domain");Need(root.is_absolute()&&root.lexically_normal()==root&&std::filesystem::canonical(root)==root,"canonical explicit companion development root");Fd parent(open(root.c_str(),O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC));struct stat st{};Need(parent.n>=0&&fstat(parent.n,&st)==0&&Owned(st,true),"owned companion development root");Fd marker(openat(parent.n,MarkerName,O_RDONLY|O_NOFOLLOW|O_CLOEXEC));Need(marker.n>=0&&fstat(marker.n,&st)==0&&Owned(st,false)&&st.st_size==sizeof(DevelopmentMarker)-1,"explicit companion marker");std::array<std::byte,sizeof(DevelopmentMarker)-1>text;Fully(marker.n,text);Need(memcmp(text.data(),DevelopmentMarker,text.size())==0,"companion marker content");Need(mkdirat(parent.n,DirectoryName,0700)==0||errno==EEXIST,"companion child creation");Fd child(openat(parent.n,DirectoryName,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC));Need(child.n>=0&&fstat(child.n,&st)==0&&Owned(st,true),"owned companion child");return Store(child.Release(),limits);}catch(const std::exception&e){error=e.what();return{};}}
std::vector<std::string>Store::Keys(std::string&error)const noexcept{try{error.clear();Need(directory>=0,"closed companion enumeration");auto lock=Lock(directory);int fd=openat(directory,".",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);Need(fd>=0,"compound enumeration fd");DIR*dir=fdopendir(fd);if(!dir){close(fd);throw std::runtime_error("compound enumeration stream");}std::vector<std::string>keys;size_t bytes=0,scanned=0;bool valid=true;errno=0;while(auto*e=readdir(dir)){std::string name=e->d_name;if(name=="."||name==".."||name==".lock")continue;struct stat st{};if(++scanned>limits.files||fstatat(directory,name.c_str(),&st,AT_SYMLINK_NOFOLLOW)||!Owned(st,false)||st.st_size<0||uint64_t(st.st_size)>MaxItemBytes||size_t(st.st_size)>limits.bytes-bytes){valid=false;break;}bytes+=st.st_size;if(name.size()==73&&name.ends_with(".befetchc")&&Hex(std::string_view(name).substr(0,64)))keys.push_back(name.substr(0,64));else if(!name.starts_with(".pending-")){valid=false;break;}}if(errno)valid=false;closedir(dir);Need(valid,"compound enumeration shape/budget");std::sort(keys.begin(),keys.end());return keys;}catch(const std::exception&e){error=e.what();return{};}}
bool Store::Write(const Companion&c,const SourceRequirement&s,std::string&error,Cancellation cancel)const noexcept{std::string temp;bool owns=false;try{
 error.clear();Need(directory>=0,"closed companion store");Validate(c,s);auto lock=Lock(directory);Need(!cancel(),"companion publication cancelled");CountSink count;Payload(count,c);Budget(directory,limits,count.bytes+HeaderBytes);const auto name=Key(c)+".befetchc";struct stat old{};if(fstatat(directory,name.c_str(),&old,AT_SYMLINK_NOFOLLOW)==0)Need(Owned(old,false)&&old.st_size<=MaxItemBytes,"owned prior compound target");else Need(errno==ENOENT,"compound target stat");static std::atomic<uint64_t>sequence{};temp=".pending-"+std::to_string(getpid())+"-"+std::to_string(sequence++);Fd fd(openat(directory,temp.c_str(),O_CREAT|O_EXCL|O_RDWR|O_NOFOLLOW|O_CLOEXEC,0600));Need(fd.n>=0,"exclusive companion temp");owns=true;
 std::array<std::byte,HeaderBytes>zero{};size_t at=0;while(at<zero.size()){auto n=write(fd.n,zero.data()+at,zero.size()-at);if(n<0&&errno==EINTR)continue;Need(n>0,"compound header reserve");at+=n;}FileSink sink(fd.n);Payload(sink,c);Need(sink.bytes==count.bytes,"compound streaming extent");auto hash=sink.Finish();auto header=Header(count.bytes,hash);at=0;while(at<header.size()){auto n=pwrite(fd.n,header.data()+at,header.size()-at,at);if(n<0&&errno==EINTR)continue;Need(n>0,"compound header commit");at+=n;}Need(fsync(fd.n)==0,"compound fsync");auto checked=CheckFile(fd.n);Need(checked.first==count.bytes&&checked.second==hash,"compound readback digest");Need(close(fd.Release())==0,"compound close");Need(!cancel(),"companion publication cancelled");Need(renameat(directory,temp.c_str(),directory,name.c_str())==0,"compound atomic publication");temp.clear();return true;
 }catch(const std::exception&e){error=e.what();if(owns&&!temp.empty())unlinkat(directory,temp.c_str(),0);return false;}}
std::optional<Companion>Store::Read(std::string_view key,const SourceRequirement&s,std::string&error)const noexcept{try{error.clear();SourceValid(s);Need(directory>=0&&Hex(key),"compound lookup identity");auto lock=Lock(directory);Fd fd(openat(directory,(std::string(key)+".befetchc").c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC));Need(fd.n>=0,"compound open");auto before=FileShape(fd.n);auto[length,hash]=ReadFileHeader(fd.n,before.st_size);FileInput r(fd.n,length,hash);auto c=ReadPayload(r,s);Stable(before,FileShape(fd.n));Need(Key(c)==key,"compound locator key mismatch");return std::optional<Companion>(std::move(c));}catch(const std::exception&e){error=e.what();return{};}}
}
