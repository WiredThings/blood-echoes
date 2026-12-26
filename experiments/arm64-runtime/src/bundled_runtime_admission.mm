// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#include "bundled_runtime_admission.h"
#include "gpu_preparation/worker_code_identity.h"
#include <dlfcn.h>
#include <functional>
#include <CommonCrypto/CommonDigest.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/machine.h>
#include <array>
#include <algorithm>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <set>
#include <stdexcept>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

namespace BbBundledRuntime {
namespace {
namespace fs=std::filesystem;
constexpr size_t Small=1024*1024, Large=512*1024*1024;
void Need(bool value,const char*why){if(!value)throw std::runtime_error(std::string("bundled runtime admission: ")+why);}
struct Fd {int value;explicit Fd(int v):value(v){Need(v>=0,"code file unavailable");}~Fd(){close(value);}Fd(const Fd&)=delete;};
bool Owner(uid_t uid){return uid==0||uid==getuid();}
bool Same(const struct stat&a,const struct stat&b){return a.st_dev==b.st_dev&&a.st_ino==b.st_ino&&a.st_uid==b.st_uid&&a.st_gid==b.st_gid&&a.st_flags==b.st_flags&&a.st_mode==b.st_mode&&a.st_nlink==b.st_nlink&&a.st_size==b.st_size&&a.st_mtimespec.tv_sec==b.st_mtimespec.tv_sec&&a.st_mtimespec.tv_nsec==b.st_mtimespec.tv_nsec&&a.st_ctimespec.tv_sec==b.st_ctimespec.tv_sec&&a.st_ctimespec.tv_nsec==b.st_ctimespec.tv_nsec;}
struct stat Shape(const fs::path&p,bool directory=false){
 Need(p.is_absolute()&&p==p.lexically_normal()&&p==fs::canonical(p),"canonical no-link code path required");struct stat value{};
 Need(!lstat(p.c_str(),&value)&&Owner(value.st_uid)&&!(value.st_mode&0022)&&
      (directory?S_ISDIR(value.st_mode):(S_ISREG(value.st_mode)&&value.st_nlink==1)),"code must be root/current-user owned and plain");return value;
}
std::string Hex(const std::array<unsigned char,CC_SHA256_DIGEST_LENGTH>&bytes){constexpr char chars[]="0123456789abcdef";std::string out;out.reserve(64);for(auto byte:bytes){out+=chars[byte>>4];out+=chars[byte&15];}return out;}
bool IsHex(const std::string&s){return s.size()==64&&s.find_first_not_of("0123456789abcdef")==s.npos;}
struct ReadResult {std::vector<unsigned char> bytes;std::string sha256;};
struct Ledger {
 std::map<fs::path,struct stat> files;std::map<fs::path,std::string> digests;size_t total=0;
 ReadResult Read(const fs::path&p,size_t maximum,bool retain){
  const auto before=Shape(p);Need(before.st_size>0&&uint64_t(before.st_size)<=maximum,"code file size limit");
  Need(uint64_t(before.st_size)<=2ull*1024*1024*1024-total,"code closure byte limit");total+=size_t(before.st_size);
  Fd input(open(p.c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC));struct stat opened{};Need(!fstat(input.value,&opened)&&Same(before,opened),"code replaced before read");
  ReadResult result;if(retain)result.bytes.reserve(size_t(before.st_size));CC_SHA256_CTX hash;CC_SHA256_Init(&hash);std::array<unsigned char,65536> block{};size_t count=0;
  for(;;){const auto n=read(input.value,block.data(),block.size());if(n<0&&errno==EINTR)continue;Need(n>=0,"code read failed");if(!n)break;count+=size_t(n);Need(count<=size_t(before.st_size),"code grew during read");CC_SHA256_Update(&hash,block.data(),CC_LONG(n));if(retain)result.bytes.insert(result.bytes.end(),block.begin(),block.begin()+n);}
  struct stat after{};Need(count==size_t(before.st_size)&&!fstat(input.value,&after)&&Same(before,after)&&Same(before,Shape(p)),"code changed during read");
  auto found=files.find(p);Need(found==files.end()||Same(found->second,before),"code replaced between observations");files[p]=before;Need(files.size()<=192,"code closure file count");
  std::array<unsigned char,CC_SHA256_DIGEST_LENGTH> bytes;CC_SHA256_Final(bytes.data(),&hash);result.sha256=Hex(bytes);digests[p]=result.sha256;return result;
 }
 void Stable()const{for(const auto&[p,before]:files)Need(Same(before,Shape(p)),"code closure changed before admission");}
};
std::string Text(id value){
 Need([value isKindOfClass:[NSString class]],"manifest string required");NSData*bytes=[value dataUsingEncoding:NSUTF8StringEncoding];Need(bytes&&bytes.length<=4096,"bounded manifest UTF-8 required");std::string result(static_cast<const char*>(bytes.bytes),bytes.length);Need(result.find('\0')==result.npos,"NUL in manifest string");return result;
}
NSDictionary* Object(id value){Need([value isKindOfClass:[NSDictionary class]],"manifest object required");return value;}
id At(NSDictionary*value,NSString*key){id item=value[key];Need(item!=nil,"manifest field missing");return item;}
bool Boolean(id value){Need(value&&CFGetTypeID((__bridge CFTypeRef)value)==CFBooleanGetTypeID(),"manifest boolean required");return [value boolValue];}
bool One(id value){return [value isKindOfClass:[NSNumber class]]&&CFGetTypeID((__bridge CFTypeRef)value)!=CFBooleanGetTypeID()&&!CFNumberIsFloatType((__bridge CFNumberRef)value)&&[value longLongValue]==1;}
NSDictionary* Json(const ReadResult&raw){
 NSError*error=nil;id value=[NSJSONSerialization JSONObjectWithData:[NSData dataWithBytes:raw.bytes.data() length:raw.bytes.size()] options:0 error:&error];Need(value&&!error,"invalid package JSON");return Object(value);
}
std::string InfoId(const fs::path&app,Ledger&ledger){
 auto raw=ledger.Read(app/"Contents/Info.plist",Small,true);CFDataRef data=CFDataCreate(kCFAllocatorDefault,raw.bytes.data(),raw.bytes.size());Need(data,"plist data unavailable");
 CFErrorRef error=nullptr;CFPropertyListRef plist=CFPropertyListCreateWithData(kCFAllocatorDefault,data,kCFPropertyListImmutable,nullptr,&error);CFRelease(data);
 if(error)CFRelease(error);Need(plist,"invalid actual outer Info.plist");
 try{
  Need(CFGetTypeID(plist)==CFDictionaryGetTypeID(),"actual Info.plist must be a dictionary");auto identifier=CFDictionaryGetValue(static_cast<CFDictionaryRef>(plist),CFSTR("CFBundleIdentifier"));
  Need(identifier&&CFGetTypeID(identifier)==CFStringGetTypeID()&&CFStringGetLength(static_cast<CFStringRef>(identifier))<=256,"actual outer bundle identifier missing");
  std::array<char,1024> buffer{};Need(CFStringGetCString(static_cast<CFStringRef>(identifier),buffer.data(),buffer.size(),kCFStringEncodingUTF8),"bundle identifier UTF-8");std::string value=buffer.data();CFRelease(plist);return value;
 }catch(...){CFRelease(plist);throw;}
}
fs::path Relative(const fs::path&root,const std::string&name){fs::path rel=name;Need(!rel.empty()&&!rel.is_absolute()&&rel==rel.lexically_normal()&&rel!="."&&name.find('\0')==name.npos,"package relative role required");for(const auto&part:rel)Need(part!="..","package role escaped");return root/rel;}
std::map<std::string,std::string> Hashes(id value,size_t limit){
 auto object=Object(value);Need(object.count>0&&object.count<=limit,"bounded code closure map required");std::map<std::string,std::string> result;
 for(id key in object){auto name=Text(key),digest=Text(object[key]);Need(IsHex(digest),"package SHA256 required");result.emplace(std::move(name),std::move(digest));}return result;
}
struct RolePath {Role role;const char*relative;};
constexpr const char* BbcpuCpuPath="bin/Bloodborne bbcpu Game.app/Contents/MacOS/bb-probe-metal";
constexpr const char* BbcpuPreparerPath="bin/bbcpu-tools/bbcpu-code-preparer";
constexpr RolePath Roles[]={{Role::CpuTop,"bin/bb-probe-metal"},{Role::CpuNested,"bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal"},{Role::Gpu,"bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu"},{Role::PsoWorker,"bin/game-pso-preparer"},{Role::ModuleWorker,"bin/game-module-preparer"},{Role::BbcpuCpu,BbcpuCpuPath},{Role::BbcpuPreparer,BbcpuPreparerPath}};
struct CpuKit {
 std::map<std::string,std::string> files;std::string host;
 static constexpr const char* Abi="bin/bbcpu-tools/bbcpu-abi-identity.json";
};
CpuKit BbcpuKit(NSDictionary*native,const fs::path&code,Ledger&ledger){
 CpuKit kit;auto mode=Text(At(native,@"game_runtime"));
 if(mode=="fex-arm64")return kit;
 Need(mode=="arm64","unknown formal CPU runtime");id names=At(native,@"cpu_backends");
 Need([names isKindOfClass:[NSArray class]]&&[(NSArray*)names isEqualToArray:@[@"fex",@"bbcpu"]],"explicit independent CPU backends required");
 auto raw=ledger.Read(code/"BBCPU-COMPONENT.json",Small,true);Need(raw.sha256==Text(At(native,@"cpu_component_sha256")),"CPU component descriptor SHA mismatch");
 auto doc=Json(raw);Need((One(At(doc,@"schema"))||[At(doc,@"schema") isEqual:@2])&&!Boolean(At(doc,@"development_only"))&&Text(At(doc,@"backend"))=="bbcpu"&&Text(At(doc,@"default_execution"))=="static"&&One(At(doc,@"runtime_image_export")),"formal static bbcpu component required");
 for(auto [key,name]:std::initializer_list<std::pair<NSString*,const char*>>{{@"cpu",BbcpuCpuPath},{@"preparer",BbcpuPreparerPath},{@"scanner","bin/bbcpu-tools/bbcpu-scan"},{@"generator","bin/bbcpu-tools/bbrecomp"},{@"abi",CpuKit::Abi}}){
  auto role=Object(At(doc,key));auto path=Text(At(role,@"path")),sha=Text(At(role,@"sha256"));
  Need(path==name&&IsHex(sha),"CPU role path/digest mismatch");kit.files.emplace(path,sha);
 }
 for(const auto&[name,sha]:Hashes(At(doc,@"runtime_dependencies"),64)){
  const auto path=fs::path(name);Relative(code,name);
  Need(name.starts_with("bbcpu-deps/lib/")&&path.extension()==".dylib"&&kit.files.emplace(name,sha).second,"CPU dependency role mismatch");
  if(path.filename()=="libbbgpu.dylib"){Need(kit.host.empty(),"duplicate CPU renderer host");kit.host=name;}
 }
 Need(!kit.host.empty(),"CPU renderer host dependency missing");return kit;
}
std::map<std::string,std::string> FexKit(NSDictionary*native,const fs::path&code,Ledger&ledger){
 std::map<std::string,std::string> files;
 const bool present=fs::symlink_status(code/"FEX-COMPONENT.json").type()!=fs::file_type::not_found;
 if(!native[@"fex_preparation"]&&!present)return files;
 Need((Text(At(native,@"game_runtime"))=="fex-arm64"||Text(At(native,@"game_runtime"))=="arm64")&&Text(At(native,@"fex_preparation"))=="auto"&&present,"automatic FEX component missing");
 auto raw=ledger.Read(code/"FEX-COMPONENT.json",Small,true);Need(raw.sha256==Text(At(native,@"fex_component_sha256")),"FEX component digest mismatch");
 auto doc=Json(raw);Need(One(At(doc,@"schema"))&&!Boolean(At(doc,@"development_only"))&&Boolean(At(doc,@"automatic_default"))&&Text(At(doc,@"backend"))=="fex","formal automatic FEX component required");
 auto add=[&](id value,const char*name){auto row=Object(value);Need(row.count==2&&Text(At(row,@"path"))==name,"FEX actual role mismatch");auto sha=Text(At(row,@"sha256"));Need(IsHex(sha),"FEX role digest missing");files.emplace(name,sha);};
 add(At(doc,@"cpu"),"bin/bb-probe-metal");id aliases=At(doc,@"cpu_aliases");Need([aliases isKindOfClass:[NSArray class]]&&[(NSArray*)aliases count]==1,"exact FEX aliases required");
 add([(NSArray*)aliases objectAtIndex:0],"bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal");add(At(doc,@"scanner"),"bin/fex-disk-tools/bbcpu-scan");
 auto deps=Object(At(doc,@"runtime_dependencies"));Need(deps.count<=64,"bounded FEX dependencies required");
 for(id key in deps){auto name=Text(key),sha=Text(deps[key]);auto rel=fs::path(name);Relative(code,name);
  Need((rel.parent_path()=="deps-metal-arm64/lib"||rel.parent_path()=="fex-disk-deps/lib")&&rel.extension()==".dylib"&&IsHex(sha)&&files.emplace(name,sha).second,"invalid FEX dependency role");}
 return files;
}
std::optional<std::pair<RolePath,fs::path>> Locate(const fs::path&executable){
 const auto text=executable.string();for(auto item:Roles){const auto suffix="/"+std::string(item.relative);if(!text.ends_with(suffix))continue;auto code=executable;for(const auto&part:fs::path(item.relative)){(void)part;code=code.parent_path();}
  if(code.filename()=="bbport"&&code.parent_path().filename()=="Resources"&&code.parent_path().parent_path().filename()=="Contents"&&code.parent_path().parent_path().parent_path().extension()==".app")return std::pair(item,code);
 }return std::nullopt;
}
bool FormalAncestor(const fs::path&executable){
 size_t count=0;for(auto current=executable.parent_path();!current.empty()&&current!=current.parent_path();current=current.parent_path()){
  if(current.extension()!=".app")continue;Need(++count<=8,"application nesting bound");
  if(!fs::exists(current/"Contents/Info.plist"))continue;Ledger info;if(InfoId(current,info)=="io.github.bbport.optimized")return true;
 }return false;
}
struct Image {std::vector<std::string> edges,rpaths;};
Image MachO(const fs::path&p,uint32_t kind,const Ledger&ledger,bool all_loads=false){
 auto record=ledger.files.find(p);Need(record!=ledger.files.end(),"Mach-O image not SHA-admitted");Fd file(open(p.c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC));struct stat before{};Need(!fstat(file.value,&before)&&Same(record->second,before),"Mach-O image changed");
 mach_header_64 header{};Need(pread(file.value,&header,sizeof(header),0)==sizeof(header)&&header.magic==MH_MAGIC_64&&header.cputype==CPU_TYPE_ARM64&&header.filetype==kind&&header.ncmds<=4096&&header.sizeofcmds<=Small&&sizeof(header)+uint64_t(header.sizeofcmds)<=uint64_t(before.st_size),"thin ARM64 image/commands required");
 std::vector<unsigned char> commands(header.sizeofcmds);Need(pread(file.value,commands.data(),commands.size(),sizeof(header))==ssize_t(commands.size()),"Mach-O command read");Image result;size_t at=0;
 auto string=[&](const load_command&command,uint32_t offset){Need(offset>=sizeof(load_command)&&offset<command.cmdsize,"Mach-O string offset");const auto*begin=reinterpret_cast<const char*>(commands.data()+at+offset);const auto*end=static_cast<const char*>(memchr(begin,0,command.cmdsize-offset));Need(end&&end>begin&&end-begin<=4096,"Mach-O command string");return std::string(begin,end);};
 for(uint32_t i=0;i<header.ncmds;++i){Need(at+sizeof(load_command)<=commands.size(),"Mach-O command extent");load_command command;memcpy(&command,commands.data()+at,sizeof(command));Need(command.cmdsize>=sizeof(command)&&command.cmdsize%8==0&&command.cmdsize<=commands.size()-at,"Mach-O command size");
  if(command.cmd==LC_LOAD_DYLIB||command.cmd==LC_LOAD_WEAK_DYLIB||command.cmd==LC_REEXPORT_DYLIB||command.cmd==LC_LOAD_UPWARD_DYLIB||command.cmd==LC_LAZY_LOAD_DYLIB){Need(command.cmdsize>=sizeof(dylib_command),"Mach-O dylib command size");dylib_command dylib;memcpy(&dylib,commands.data()+at,sizeof(dylib));auto edge=string(command,dylib.dylib.name.offset);if(all_loads||fs::path(edge).filename().string().starts_with("libbbgpu"))result.edges.push_back(std::move(edge));}
  if(all_loads)Need(command.cmd!=LC_DYLD_ENVIRONMENT,"worker dynamic loader environment command unsupported");
  if(command.cmd==LC_RPATH){Need(command.cmdsize>=sizeof(rpath_command),"Mach-O RPATH command size");rpath_command rpath;memcpy(&rpath,commands.data()+at,sizeof(rpath));result.rpaths.push_back(string(command,rpath.path.offset));Need(result.rpaths.size()<=64,"Mach-O RPATH count");}at+=command.cmdsize;
 }Need(at==commands.size(),"Mach-O command trailing bytes");struct stat after{};Need(!fstat(file.value,&after)&&Same(before,after)&&Same(before,Shape(p)),"Mach-O changed during command read");return result;
}
fs::path Resolve(const fs::path&target,const std::string&edge,const std::vector<std::string>&rpaths){
 auto expand=[&](const std::string&value)->fs::path{
  for(auto prefix:{std::string("@loader_path/"),std::string("@executable_path/")})if(value.starts_with(prefix))return target.parent_path()/value.substr(prefix.size());
  if(value=="@loader_path"||value=="@executable_path")return target.parent_path();Need(value.starts_with("/"),"unresolved package load path");return value;
 };
 if(!edge.starts_with("@rpath/"))return fs::canonical(expand(edge));
 const fs::path suffix=edge.substr(7);Need(!suffix.is_absolute(),"invalid package RPATH suffix");for(const auto&part:suffix)Need(part!="..","package RPATH suffix escaped");
 std::set<fs::path> matches;for(const auto&entry:rpaths){auto candidate=expand(entry)/suffix;if(fs::exists(candidate))matches.insert(fs::canonical(candidate));}
 Need(matches.size()==1,"package RPATH must resolve uniquely");return *matches.begin();
}

// Only actual native load edges choose a worker's executable authority. A
// standalone module worker has a separate renderer capture-provenance role.
constexpr auto ModuleRendererRole="bin/gpu-metal-arm64/libbbgpu.dylib";
struct StaticModuleRendererProof {
 fs::path renderer;
 std::string sha256;
};
bool SystemImage(const fs::path&p){
 const auto name=p.string();return p.is_absolute()&&p==p.lexically_normal()&&
  (name.starts_with("/usr/lib/")||name.starts_with("/System/Library/"));
}
fs::path ExpandWorkerPath(const std::string&value,const fs::path&image,const fs::path&executable){
 for(const auto&[prefix,base]:std::initializer_list<std::pair<std::string,fs::path>>{{"@loader_path",image.parent_path()},{"@executable_path",executable.parent_path()}}){
  if(value==prefix)return base;
  if(value.starts_with(prefix+"/"))return(base/value.substr(prefix.size()+1)).lexically_normal();
 }
 Need(fs::path(value).is_absolute(),"worker unresolved load path");return fs::path(value).lexically_normal();
}
std::optional<fs::path> WorkerEdge(const fs::path&image,const fs::path&executable,const std::string&edge,const std::vector<fs::path>&rpaths){
 auto checked=[](const fs::path&p){auto normal=p.lexically_normal();Need(fs::canonical(normal)==normal,"worker load path alias/link");return normal;};
 if(!edge.starts_with("@rpath/")){
  auto path=ExpandWorkerPath(edge,image,executable);if(SystemImage(path))return std::nullopt;return checked(path);
 }
 const fs::path suffix=edge.substr(7);Need(!suffix.empty()&&!suffix.is_absolute()&&suffix==suffix.lexically_normal(),"worker RPATH suffix shape");for(const auto&part:suffix)Need(part!="..","worker RPATH suffix escaped");
 // dyld uses the ordered runpath stack: a later declared same-name image
 // does not make its first existing, admitted resolution ambiguous.
 for(const auto&entry:rpaths){auto path=(entry/suffix).lexically_normal();if(!fs::exists(path))continue;auto resolved=checked(path);if(SystemImage(resolved))return std::nullopt;return resolved;}
 Need(false,"worker RPATH has no existing candidate");return std::nullopt;
}
bool RendererImage(const fs::path&path){return path.filename().string().starts_with("libbbgpu");}
void AdmitWorkerGraph(Admission&result,const std::map<std::string,std::string>&declared,
                      Ledger&ledger,bool detached){
 std::map<fs::path,std::string>roles;for(const auto&[name,sha]:declared)roles.emplace(Relative(result.code_root,name),name);
 const auto renderer=Relative(result.code_root,ModuleRendererRole);
 std::map<fs::path,Image>images;std::set<std::pair<fs::path,std::vector<fs::path>>>seen;size_t visits=0;
 std::function<void(const fs::path&,const std::vector<fs::path>&)>visit;
 visit=[&](const fs::path&path,const std::vector<fs::path>&inherited){
  Need(++visits<=512,"worker dependency traversal bound");auto role=roles.find(path);Need(role!=roles.end(),"worker load edge outside declared native roles");
  if(!images.contains(path)){
   const auto pinned=ledger.digests.find(path);
   const auto hash=pinned==ledger.digests.end()?ledger.Read(path,Large,false).sha256:pinned->second;
   Need(hash==declared.at(role->second),"worker native dependency SHA mismatch");
   result.runtime.emplace(role->second,path);result.runtime_sha256.emplace(role->second,hash);
   images.emplace(path,MachO(path,path==result.executable?MH_EXECUTE:MH_DYLIB,ledger,true));
  }
  const auto&image=images.at(path);std::vector<fs::path>rpaths;
  auto append=[&](const fs::path&p){if(std::find(rpaths.begin(),rpaths.end(),p)==rpaths.end())rpaths.push_back(p);Need(rpaths.size()<=64,"worker inherited RPATH bound");};
  for(const auto&entry:image.rpaths)append(ExpandWorkerPath(entry,path,result.executable));for(const auto&entry:inherited)append(entry);
  if(!seen.emplace(path,rpaths).second)return;
  size_t renderer_edges=0;
  for(const auto&edge:image.edges){
   const bool renderer_name=RendererImage(edge);
   Need(!detached||!renderer_name,"detached worker has a renderer load edge");
   auto dependency=WorkerEdge(path,result.executable,edge,rpaths);if(!dependency)continue;
   if(renderer_name||RendererImage(*dependency)||*dependency==renderer){
    Need(!detached&&*dependency==renderer,"worker renderer load edge mismatch");
    ++renderer_edges;
   }
   visit(*dependency,rpaths);
  }
  if(path==result.executable)Need(renderer_edges==(detached?0:1),"worker actual renderer load edge missing/ambiguous");
 };
 visit(result.executable,{});
 Need(result.runtime.contains(ModuleRendererRole)!=detached,"worker renderer closure differs from its linkage");
}
std::vector<fs::path> LoadedImages(){
 std::vector<fs::path>images;auto count=_dyld_image_count();Need(count<=4096,"worker loaded image count bound");
 for(uint32_t n=0;n<count;++n){const char*path=_dyld_get_image_name(n);Need(path&&*path,"worker loaded image path missing");images.emplace_back(path);}return images;
}
void WorkerLoadedImages(const Admission&admission,const std::vector<fs::path>&images,bool detached=false){
 const auto renderer_role=admission.runtime.find(ModuleRendererRole);
 Need((renderer_role==admission.runtime.end())==detached,"worker renderer role differs from its linkage");
 bool executable=false,renderer=false;
 for(const auto&image:images){
  Need(!detached||!RendererImage(image),"detached worker loaded a renderer");
  if(SystemImage(image))continue;
  const auto canonical=fs::canonical(image);Need(canonical==image,"worker loaded image alias");
  bool found=false;for(const auto&[name,path]:admission.runtime)if(path==canonical){found=true;break;}
  Need(found,"worker actually loaded image outside verified closure");
  executable=executable||canonical==admission.executable;
  renderer=renderer||(renderer_role!=admission.runtime.end()&&canonical==renderer_role->second);
 }
 Need(executable&&(renderer!=detached),"worker actual executable/renderer differs from admitted linkage");
}
WorkerCodeDigest DigestBytes(const std::string&digest){
 Need(IsHex(digest),"worker provenance digest shape");
 const auto nibble=[](char c){return c<='9'?c-'0':c-'a'+10;};
 WorkerCodeDigest result{};
 for(size_t n=0;n<result.size();++n)result[n]=(nibble(digest[n*2])<<4)|nibble(digest[n*2+1]);
 return result;
}
std::optional<WorkerCodeDigest> ObservedWorkerDigest(const std::optional<Admission>&admission,const Ledger&ledger,const fs::path&backend,const fs::path&loaded_library,const std::vector<fs::path>&loaded){
 if(!admission||!admission->IsWorker())return std::nullopt;
 const auto expected=admission->runtime.find(ModuleRendererRole);
 Need(expected!=admission->runtime.end()&&backend==expected->second&&loaded_library==backend,"worker selected/loaded backend is not admitted renderer");
 auto pin=ledger.files.find(backend);auto digest=ledger.digests.find(backend);
 Need(pin!=ledger.files.end()&&digest!=ledger.digests.end()&&digest->second==admission->runtime_sha256.at(expected->first)&&IsHex(digest->second),"worker backend was not actually SHA observed");
 ledger.Stable();WorkerLoadedImages(*admission,loaded);
 Fd file(open(backend.c_str(),O_RDONLY|O_NOFOLLOW|O_CLOEXEC));struct stat before{};
 Need(!fstat(file.value,&before)&&Same(pin->second,before)&&Same(before,Shape(backend)),"worker backend access/pin changed");
 const auto result=DigestBytes(digest->second);
 struct stat after{};Need(!fstat(file.value,&after)&&Same(before,after),"worker backend changed during digest handoff");ledger.Stable();return result;
}
Ledger AdmitStaticModuleRenderer(const StaticModuleRendererProof&proof){
 // The producer renderer is outside the load graph. Read the actual
 // declared code bytes once, on the first captured-source request.
 Ledger producer;
 Need(producer.Read(proof.renderer,Large,false).sha256==proof.sha256,
      "static module renderer provenance SHA mismatch");
 MachO(proof.renderer,MH_DYLIB,producer,true);
 producer.Stable();return producer;
}
WorkerCodeDigest ObservedStaticModuleRendererDigest(const Admission&admission,const Ledger&ledger,
    const StaticModuleRendererProof&proof,const Ledger&producer,const fs::path&backend,
    const fs::path&compiler_image,const std::vector<fs::path>&loaded){
 Need(admission.role==Role::ModuleWorker&&compiler_image==admission.executable&&
      backend==proof.renderer,"static module executable/renderer provenance mismatch");
 ledger.Stable();WorkerLoadedImages(admission,loaded,true);
 auto actual=producer.digests.find(backend);
 Need(actual!=producer.digests.end()&&actual->second==proof.sha256,
      "static module renderer provenance was not SHA observed");
 producer.Stable();ledger.Stable();return DigestBytes(actual->second);
}
}

static std::optional<Admission> TryAdmitObserved(const fs::path&actual_executable,
    const fs::path&qa_project,Ledger*observed,
    std::optional<StaticModuleRendererProof>*static_renderer=nullptr,
    bool*observed_detached_pso=nullptr){@autoreleasepool {
 if(static_renderer)static_renderer->reset();
 if(observed_detached_pso)*observed_detached_pso=false;
 // dyld may report a launch alias or ../ spelling. Identity follows the actual
 // target, never the alias basename; declared package closure paths stay plain.
 const auto executable=fs::canonical(fs::absolute(actual_executable));Shape(executable);const auto located=Locate(executable);
 if(!located){Need(!FormalAncestor(executable),"formal application executable role is not declared");return std::nullopt;}
 const auto [selected,code]=*located;const auto app=code.parent_path().parent_path().parent_path();Shape(app,true);Shape(code,true);Ledger ledger;
 // The outer actual Info is used, never CFBundleGetMainBundle (GPU is nested).
 const auto identifier=InfoId(app,ledger);if(identifier!="io.github.bbport.optimized")return std::nullopt;
 Admission result;result.role=selected.role;result.relative_role=selected.relative;result.executable=executable;result.app=app;result.code_root=code;result.bundle_id=identifier;
 auto native=ledger.Read(code/"NATIVE-METAL.json",Small,true);result.native_manifest_sha256=native.sha256;auto object=Json(native);
 Need(One(At(object,@"schema"))&&Boolean(At(object,@"production")),"formal component manifest required");
 id linkage=object[@"module_worker_linkage"];
 const bool static_module_bundle=linkage!=nil;
 if(static_module_bundle)Need(Text(linkage)==StaticModuleLinkage,"unknown formal module worker linkage");
 const bool static_module=static_module_bundle&&result.role==Role::ModuleWorker;
 id pso_linkage=object[@"pso_worker_linkage"];
 const bool detached_pso_bundle=pso_linkage!=nil;
 if(detached_pso_bundle)Need(Text(pso_linkage)==StaticPsoLinkage,"unknown formal PSO worker linkage");
 const bool detached_pso=detached_pso_bundle&&result.role==Role::PsoWorker;
 const bool worker=result.IsWorker();const auto kit=BbcpuKit(object,code,ledger);const auto fex=FexKit(object,code,ledger);result.fex_disk_preparation=!worker&&!fex.empty();
 if(selected.role==Role::BbcpuCpu||selected.role==Role::BbcpuPreparer)Need(!kit.files.empty(),"selected bbcpu role is not declared");
 const auto declared=Hashes(At(object,@"frozen_runtime"),128);std::set<std::string> allowed={"bin/gpu-metal/libbbgpu.dylib","bin/gpu-metal-arm64/libbbgpu.dylib","bin/gpu-net/libbbnet.dylib"};for(size_t i=0;i<5;++i)allowed.insert(Roles[i].relative);
 for(const auto&[name,sha]:kit.files){allowed.insert(name);Need(declared.contains(name)&&declared.at(name)==sha,"frozen CPU kit descriptor differs");}
 for(const auto&[name,sha]:fex){allowed.insert(name);Need(declared.contains(name)&&declared.at(name)==sha,"frozen FEX descriptor differs");}
 for(const auto&[name,digest]:declared){Need(allowed.contains(name),"unknown frozen runtime role");auto file=Relative(code,name);if(!worker){Need(ledger.Read(file,Large,false).sha256==digest,"frozen runtime SHA mismatch");result.runtime[name]=file;result.runtime_sha256[name]=digest;}}
 for(auto name:{"bin/gpu-metal/libbbgpu.dylib","bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu","bin/gpu-metal-arm64/libbbgpu.dylib","bin/game-pso-preparer","bin/game-module-preparer"})Need(declared.contains(name),"formal runtime component missing");
 Need(declared.contains("bin/bb-probe-metal")||declared.contains("bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal"),"formal CPU role missing");Need(declared.contains(result.relative_role)&&Relative(code,result.relative_role)==executable,"actual executable is not in frozen runtime");
 auto local=Json(ledger.Read(code/"ARM64-LOCAL-PREPARATION.json",Small,true));Need(One(At(local,@"schema")),"local tool closure schema");const auto tools=Hashes(At(local,@"runtime_tools"),128),support_files=Hashes(At(local,@"runtime_support"),8);
 for(const auto&[name,digest]:tools){Need(fs::path(name).filename()==name&&fs::path(name).extension()==".py","tool must be an exact Python basename");auto file=Relative(code/"native-runtime-tools",name);if(!worker){Need(ledger.Read(file,2*Small,false).sha256==digest,"bundled tool SHA mismatch");result.tools[name]=file;result.tools_sha256[name]=digest;}}
 Need(tools.contains("launcher_local_aot.py")&&tools.contains("prepare_module_metadata.py"),"required bundled tool missing");
 const std::set<std::string> support={"vendor/blood_echoes/loader/prepare.py","vendor/blood_echoes/loader/game_check.py"};Need(support_files.size()==support.size(),"exact original parser closure required");
 for(const auto&[name,digest]:support_files){Need(support.contains(name),"unknown parser closure path");auto file=Relative(code,name);if(!worker){Need(ledger.Read(file,2*Small,false).sha256==digest,"bundled parser SHA mismatch");result.support[name]=file;result.support_sha256[name]=digest;}}
 const auto bootstrap=Text(At(local,@"startup_bootstrap_sha256"));Need(IsHex(bootstrap),"bundled startup digest missing");if(!worker)Need(ledger.Read(code/"tools/macos/local_metal_startup.py",2*Small,false).sha256==bootstrap,"bundled startup SHA mismatch");
 auto parity=Json(ledger.Read(code/"SOURCE-PARITY.json",Small,true));const auto scripts=Hashes(At(parity,@"effective_sources"),32);Need(scripts.size()==16,"complete original script closure required");for(const auto&[name,digest]:scripts){auto path=Relative(code,name);if(!worker)Need(ledger.Read(path,2*Small,false).sha256==digest,"effective script SHA mismatch");}
 if(worker)AdmitWorkerGraph(result,declared,ledger,static_module||detached_pso);
 if(!worker)
 for(const auto&[name,file]:result.runtime){
  if(name==CpuKit::Abi&&kit.files.contains(name)){Json(ledger.Read(file,Small,true));continue;}
  if(name=="bin/game-pso-preparer"&&detached_pso_bundle){
   // The parent checks the same transitive graph using its existing code pins.
   // The renderer stays admitted as a separate runtime role, never a worker edge.
   Admission pso;pso.role=Role::PsoWorker;pso.executable=file;pso.code_root=code;
   AdmitWorkerGraph(pso,declared,ledger,true);
   continue;
  }
  const auto image=MachO(file,file.extension()==".dylib"?MH_DYLIB:MH_EXECUTE,ledger);
  if(kit.files.contains(name)){
   bool host=false;
   for(const auto&edge:image.edges){const auto resolved=Resolve(file,edge,image.rpaths);bool declared=false;
    for(const auto&[role,sha]:kit.files)if(role!=CpuKit::Abi&&result.Runtime(role)==resolved){declared=true;break;}
    Need(declared,"CPU dependency edge escaped frozen kit");host=host||resolved==result.Runtime(kit.host);
   }
   if(name==BbcpuCpuPath||name==BbcpuPreparerPath)Need(host,"CPU actual renderer host edge missing");
   continue;
  }
  const fs::path*expected=nullptr;if(name=="bin/bb-probe-metal"||name=="bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal")expected=&result.Runtime("bin/gpu-metal/libbbgpu.dylib");
  else if(name=="bin/game-module-preparer"&&static_module_bundle)
   Need(image.edges.empty(),"standalone module worker has a renderer load edge");
  else if(name=="bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu"||name=="bin/game-pso-preparer"||name=="bin/game-module-preparer")expected=&result.Runtime(ModuleRendererRole);
  if(expected)Need(image.edges.size()==1&&Resolve(file,image.edges.front(),image.rpaths)==*expected,"actual static executable/GPU load edge mismatch");
 }
 ledger.Stable();result.static_load_edges_verified=true;if(observed)*observed=std::move(ledger);
 if(static_renderer&&static_module)
  static_renderer->emplace(StaticModuleRendererProof{Relative(code,ModuleRendererRole),declared.at(ModuleRendererRole)});
 if(observed_detached_pso)*observed_detached_pso=detached_pso;
 (void)qa_project; // nullopt is not QA authorization; consumers retain old P checks.
 return result;
}}
std::optional<Admission> TryAdmit(const fs::path&actual_executable,const fs::path&qa_project){return TryAdmitObserved(actual_executable,qa_project,nullptr);}
namespace {
struct ActualObservation {
 std::optional<Admission> admission;
 Ledger ledger;
 std::optional<StaticModuleRendererProof> static_renderer;
 bool detached_pso=false;
};
const ActualObservation& Observation(){
 static const auto result=[](){
  std::array<char,4096>path{};uint32_t size=path.size();
  Need(!_NSGetExecutablePath(path.data(),&size),"actual executable path bound");
  ActualObservation value;
  value.admission=TryAdmitObserved(path.data(),{},&value.ledger,&value.static_renderer,&value.detached_pso);
  if(value.admission&&value.admission->IsWorker()&&!value.detached_pso)
   WorkerLoadedImages(*value.admission,LoadedImages(),value.static_renderer.has_value());
  return value;
 }();return result;
}
}
const std::optional<Admission>& Actual(){
 const auto&observation=Observation();
 // The worker calls Actual at each packet boundary. Reuse code pins but
 // reject images loaded since its initial observation.
 if(observation.detached_pso)WorkerLoadedImages(*observation.admission,LoadedImages(),true);
 return observation.admission;
}
std::optional<fs::path> AdmittedStaticModuleRenderer(){
 const auto&proof=Observation().static_renderer;
 if(!proof)return std::nullopt;
 return proof->renderer;
}
std::optional<WorkerCodeDigest> AdmittedWorkerLibrarySHA256(const fs::path&backend){
 const auto&observation=Observation();if(!observation.admission||!observation.admission->IsWorker())return std::nullopt;
 Dl_info info{};Need(dladdr(reinterpret_cast<const void*>(&AdmittedWorkerLibrarySHA256),&info)&&info.dli_fname,"actual worker admission image unavailable");
 const auto image=fs::canonical(info.dli_fname);
 if(observation.static_renderer){
  const auto&proof=*observation.static_renderer;
  Need(backend==proof.renderer&&image==observation.admission->executable,
       "static module executable/renderer provenance mismatch");
  static const auto producer=AdmitStaticModuleRenderer(proof);
  const auto result=ObservedStaticModuleRendererDigest(*observation.admission,observation.ledger,
      proof,producer,backend,image,LoadedImages());
  WorkerLoadedImages(*observation.admission,LoadedImages(),true);
  return result;
 }
 auto result=ObservedWorkerDigest(observation.admission,observation.ledger,backend,image,LoadedImages());
 WorkerLoadedImages(*observation.admission,LoadedImages());return result;
}
}

extern "C" int bb_bundled_net_module_path(const char*module,const char*executable){
 try{
  const auto& admission=BbBundledRuntime::Actual();if(!admission)return -1;
  if((!admission->IsCpu()&&!admission->IsCpuPreparer())||!module||!executable||std::filesystem::canonical(executable)!=admission->executable)return 0;
  const auto found=admission->runtime.find("bin/gpu-net/libbbnet.dylib");
  return found!=admission->runtime.end()&&std::filesystem::path(module)==found->second&&std::filesystem::canonical(module)==found->second;
 }catch(const std::exception&){return 0;}
}
