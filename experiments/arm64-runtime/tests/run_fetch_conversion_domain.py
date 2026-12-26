#!/usr/bin/env python3
"""Execute exact original scalar fetch-conversion helpers without a renderer.

Only the scalar enums, original format table and existing uniqueness predicate
are compiled. This never links a shader compiler, renderer DSO or Metal. Optional
normal-source comparison establishes byte continuity, not artifact adoption.
"""
from pathlib import Path
import argparse,hashlib,json,subprocess,sys

def block(text,marker,*,semicolon=False):
 start=text.index(marker);first=text.index('{',start);level=1;at=first+1
 while level:
  if text[at]=='{':level+=1
  elif text[at]=='}':level-=1
  at+=1
 if semicolon:
  assert text[at]==';';at+=1
 return text[start:at]

def run(output,*,normal_source=None):
    base=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(base/'tools'))
    from qa_build_guard import require_no_games
    require_no_games()
    O=Path(output).absolute();O.mkdir(mode=0o700)
    src=base/'vendor/metal_api/shadps4'
    pixel=src/'video_core/amdgpu/pixel_format.h'
    surface=src/'video_core/renderer_vulkan/liverpool_to_vk.cpp'
    header=src/'video_core/renderer_vulkan/liverpool_to_vk.h'
    consumer=base/'src/game_module_preparer.mm'
    inputs={q:q.read_bytes()for q in(pixel,surface,header,consumer)}
    p=inputs[pixel].decode();s=inputs[surface].decode();h=inputs[header].decode();c=inputs[consumer].decode()
    enums=[block(p,'enum class '+name+' :',semicolon=True)for name in('DataFormat','NumberFormat','NumberClass','NumberConversion')]
    helpers=[block(p,marker)for marker in('constexpr DataFormat RemapDataFormat(', 'constexpr NumberFormat RemapNumberFormat(', 'constexpr std::optional<NumberConversion> TryMapNumberConversion(', 'constexpr NumberClass GetNumberClass(')]
    surface_table=s[s.index('static constexpr vk::FormatFeatureFlags2 BufferRead'):s.index('\nvk::Format SurfaceFormat(',s.index('vk::Format TrySurfaceFormat('))]
    unique=block(c,'AmdGpu::NumberConversion UniqueFetchConversion(')
    common='''#include <array>
    #include <span>
    #include <optional>
    #include <cstdint>
    #include <cstdio>
    #include <cstdlib>
    #include <map>
    #include <set>
    #include <stdexcept>
    #define VK_NO_PROTOTYPES
    #define VULKAN_HPP_NO_EXCEPTIONS
    #include <vulkan/vulkan.hpp>
    using u8=uint8_t; using u32=uint32_t;
    #define UNREACHABLE_MSG(...) std::abort()
    #define DEBUG_ASSERT(x) do { if(!(x)) std::abort(); } while(0)
    void Need(bool value,const char* reason) { if(!value)throw std::runtime_error(reason); }
    '''
    driver=r'''
    int main() {
     std::map<std::pair<u32,u32>,std::set<u32>> domains;
     std::puts("{\"rows\":[");
     bool first=true;
     for(u32 d=0;d<16;++d)for(u32 n=0;n<8;++n) {
      const auto df=AmdGpu::DataFormat(d),mapped_df=AmdGpu::RemapDataFormat(df);
      const auto nf=AmdGpu::NumberFormat(n),mapped_nf=AmdGpu::RemapNumberFormat(nf,df);
      const auto format=u32(Vulkan::LiverpoolToVK::TrySurfaceFormat(mapped_df,mapped_nf));
      const auto cls=u32(AmdGpu::GetNumberClass(mapped_nf));
      const auto conversion=AmdGpu::TryMapNumberConversion(nf,df);
      if(!first)std::putchar(',');first=false;
      std::printf("{\"df\":%u,\"nf\":%u,\"mapped_df\":%u,\"mapped_nf\":%u,\"format\":%u,\"class\":%u,\"conversion\":",d,n,u32(mapped_df),u32(mapped_nf),format,cls);
      if(conversion)std::printf("%u",u32(*conversion));else std::printf("null");
      std::putchar('}');
      if(format&&conversion)domains[{format,cls}].insert(u32(*conversion));
     }
     std::puts("],\"domains\":[");first=true;
     for(const auto&[key,values]:domains) {
      bool accepted=false;u32 value=99;
      try{value=u32(UniqueFetchConversion(key.first,AmdGpu::NumberClass(key.second)));accepted=true;}catch(const std::runtime_error&){}
      Need(accepted==(values.size()==1),"native unique predicate differs from enumerated domain");
      if(accepted)Need(value==*values.begin(),"native unique conversion differs");
      if(!first)std::putchar(',');first=false;
      std::printf("{\"format\":%u,\"class\":%u,\"unique_native_accepts\":%s,\"conversions\":[",key.first,key.second,accepted?"true":"false");
      bool a=true;for(auto v:values){if(!a)std::putchar(',');a=false;std::printf("%u",v);}std::printf("]}");
     }
     for(const auto cls:{AmdGpu::NumberClass::Float,AmdGpu::NumberClass::Sint,AmdGpu::NumberClass::Uint}){
      bool accepted=false;try{UniqueFetchConversion(0xffff,cls);accepted=true;}catch(const std::runtime_error&){}
      Need(!accepted,"unknown format accepted");
     }
     std::puts("]}");
    }
    '''
    text=common+'\nnamespace AmdGpu {\n'+'\n'.join(enums+helpers)+'\n}\nnamespace Vulkan::LiverpoolToVK {\n'+block(h,'struct SurfaceFormatInfo {',semicolon=True)+'\n'+surface_table+'\n}\n'+unique+'\n'+driver
    cpp=O/'enum-domain.cpp';cpp.write_text(text);binary=O/'enum-domain'
    command=['/usr/bin/clang++','-std=c++20','-O0','-I/opt/homebrew/include',str(cpp),'-o',str(binary)]
    with(O/'build.log').open('x')as log:subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=45)
    raw=subprocess.check_output([str(binary)],timeout=5);result=json.loads(raw);assert len(result['rows'])==128
    normal=Path(normal_source).resolve(strict=True)if normal_source is not None else None
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    sources={str(q.relative_to(base)):hashlib.sha256(raw).hexdigest()for q,raw in inputs.items()}
    assert all(q.read_bytes()==raw for q,raw in inputs.items()),'source changed during enum controls'
    if normal is not None:assert all(sha(normal/name)==digest for name,digest in sources.items())
    result.update(status='exact-native-scalar-enum-domain-verified',source_sha256=sources,
     normal_build_source_matched=True if normal is not None else None,command=command,cpp_sha256=sha(cpp),binary_sha256=sha(binary),
     scope='Only four exact original enums, four enum helpers, actual full surface-format/flags table and exact current UniqueFetchConversion helper compiled. Authored fatal assertion adapters; unknown formats refused. No renderer DSO, shader translator, Metal, guest, descriptor synthesis or executable product admission. No uniqueness policy change.',GPU_started=False,shader_compiler_linked=False)
    (O/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    binary.unlink()
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--normal-source',type=Path)
    args=ap.parse_args();result=run(args.output,normal_source=args.normal_source)
    print(json.dumps(dict(status=result['status'],rows=len(result['rows']),domains=len(result['domains'])),sort_keys=True))

if __name__=='__main__':main()
