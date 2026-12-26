#include "video_core/renderer_metal/mtl_local_library.h"
// SPDX-License-Identifier: GPL-2.0-or-later
// The caches' own GPU work on Metal (plan P2.4, docs/metal/cache_backend_design.md group C): the
// D11 host shaders for detiling/tiling and the fault buffer parser, and the fullscreen passes of
// the MSAA copies. Counterparts: vk_tile_kernels.cpp, vk_fault_parser.cpp, vk_blit_helper.cpp.

#include <string>
#include <cstring>
#include <memory>
#include <chrono>
#include <sys/sysctl.h>
#include "common/scope_exit.h"
#include "video_core/cache_storage.h"
#include "video_core/renderer_metal/mtl_pso_cache.h"
#include "video_core/texture_cache/tile_manager.h"
#include "bb_tiler_bounds.h"

#include "common/assert.h"
#include "common/logging/log.h"
#include "video_core/renderer_metal/mtl_runtime_impl.h"
#include "video_core/renderer_metal/mtl_presentation_format.h"
#include "video_core/renderer_metal/mtl_format_convert_source.h"
#include "video_core/renderer_metal/mtl_texture_tiling.h"

#include "video_core/host_shaders_msl/color_to_ms_depth_frag_msl.h"
#include "video_core/host_shaders_msl/fault_buffer_process_comp_msl.h"
#include "video_core/host_shaders_msl/fs_tri_vert_msl.h"
#include "video_core/host_shaders_msl/upscale_merge_comp_msl.h"
#include "video_core/host_shaders_msl/post_process_frag_msl.h"
#include "video_core/host_shaders_msl/camera_motion_comp_msl.h"
#include "video_core/host_shaders_msl/ms_image_blit_frag_msl.h"
#include "video_core/host_shaders_msl/ms_image_blit_msaa_frag_msl.h"
#include "video_core/host_shaders_msl/tiling_macro_128_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_macro_16_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_macro_32_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_macro_64_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_macro_8_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_macro_96_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_micro_128_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_micro_16_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_micro_32_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_micro_64_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_micro_8_comp_msl.h"
#include "video_core/host_shaders_msl/tiling_micro_96_comp_msl.h"

namespace Metal {
namespace H = HostShaders;
namespace {

// A 32 bit pattern that is not four equal bytes (those use the blit encoder's fillBuffer).
NSString* const FillSource = @"#include <metal_stdlib>\n"
    "using namespace metal;\n"
    "kernel void fill_u32(device uint* dst [[buffer(0)]], constant uint& value [[buffer(1)]],\n"
    "                     constant uint& count [[buffer(2)]], uint id [[thread_position_in_grid]]) {\n"
    "    if (id < count) {\n"
    "        dst[id] = value;\n"
    "    }\n"
    "}\n";

NSString* const InlineUpdateSource=@"#include <metal_stdlib>\nusing namespace metal;\n"
    "kernel void inline_update(device uint* dst [[buffer(0)]], "
    "constant uint* src [[buffer(1)]], uint i [[thread_position_in_grid]]) { dst[i] = src[i]; }\n";
NSString* const RenderInlineUpdateSource=@"#include <metal_stdlib>\nusing namespace metal;\nvertex void update(device uint* dst[[buffer(0)]],constant uint* src[[buffer(1)]],uint i[[vertex_id]]){dst[i]=src[i];}\n";

MTLCompileOptions* CompileOptions() {
    // The options of mtl_shader.mm: Metal 3.1, no fast math (the host shaders are SPIR-V ports).
    MTLCompileOptions* options = [MTLCompileOptions new];
    options.languageVersion = MTLLanguageVersion3_1;
    options.mathMode = MTLMathModeSafe;
    return options;
}

const H::Shader& TilingShader(u32 num_bits, bool is_macro) {
    switch (num_bits) {
    case 8:
        return is_macro ? H::TILING_MACRO_8_COMP : H::TILING_MICRO_8_COMP;
    case 16:
        return is_macro ? H::TILING_MACRO_16_COMP : H::TILING_MICRO_16_COMP;
    case 32:
        return is_macro ? H::TILING_MACRO_32_COMP : H::TILING_MICRO_32_COMP;
    case 64:
        return is_macro ? H::TILING_MACRO_64_COMP : H::TILING_MICRO_64_COMP;
    case 96:
        return is_macro ? H::TILING_MACRO_96_COMP : H::TILING_MICRO_96_COMP;
    case 128:
        return is_macro ? H::TILING_MACRO_128_COMP : H::TILING_MICRO_128_COMP;
    default:
        UNREACHABLE_MSG("Unsupported tiling pixel width {}", num_bits);
    }
}

std::string ErrorText(NSError* error) {
    return error ? error.localizedDescription.UTF8String : "unknown";
}
} // namespace

HostKernels::HostKernels(Device::Impl& dev_, Scheduler& scheduler_)
    : dev{dev_}, scheduler{scheduler_} {}

HostKernels::~HostKernels() = default;

#include "video_core/renderer_metal/mtl_host_pso_prepare.inc"

u32 HostKernels::BufferSlot(const H::Shader& shader, u32 binding) {
    for (const H::Binding& b : shader.bindings) {
        if (b.kind == H::Binding::Kind::Buffer && b.set == 0 && b.binding == binding) {
            return b.msl_index;
        }
    }
    UNREACHABLE_MSG("Host shader without buffer binding {}", binding);
}

id<MTLLibrary> HostKernels::Library(const H::Shader& shader, MTLFunctionConstantValues* values, bool source_only, id<MTLFunction> __strong* prepared,LocalLibrary::Origin* origin) {
    if (const auto it = libraries.find(&shader); !source_only && it != libraries.end()) {
        if(origin)*origin=it->second.origin;
        return it->second.library;
    }
    if(origin)*origin={};
    LocalLibrary::Origin actual_origin;
    NSString* source = [[NSString alloc] initWithBytes:shader.msl.data()
                                                length:shader.msl.size()
                                              encoding:NSUTF8StringEncoding];
    NSError* error = nil;
    id<MTLLibrary> library = LocalLibrary::Build(dev.device, source, CompileOptions(), &error,
        [&](id<MTLLibrary> local) {
            NSString* entry = [[NSString alloc] initWithBytes:shader.entry.data()
                length:shader.entry.size() encoding:NSUTF8StringEncoding];
            id<MTLFunction> function = shader.spec_constants.empty()
                ? [local newFunctionWithName:entry]
                : [local newFunctionWithName:entry constantValues:values error:nil];
            if (prepared) *prepared = function;
            return bool(function);
        }, !source_only, &actual_origin);
    if(warming&&!library)return nil;
    ASSERT_MSG(library, "Host shader '{}' did not compile: {}", std::string(shader.entry),
               ErrorText(error));
    if(origin)*origin=actual_origin;
    if(!warming)libraries.insert_or_assign(&shader,LibraryRecord{library,std::move(actual_origin)});
    return library;
}

id<MTLFunction> HostKernels::Function(const H::Shader& shader, const u32* constants, u32 count,LocalLibrary::Origin* origin) {
    if(origin)*origin={};
    LocalLibrary::Origin actual_origin;
    NSString* entry = [[NSString alloc] initWithBytes:shader.entry.data()
                                               length:shader.entry.size()
                                             encoding:NSUTF8StringEncoding];
    id<MTLFunction> function = nil;
    if (shader.spec_constants.empty()) {
        id<MTLLibrary> library = Library(shader, nil, false, &function,&actual_origin);
        if (!function) function = [library newFunctionWithName:entry];
        if (!function) {
            library = Library(shader, nil, true, &function,&actual_origin);
            if (!function) function = [library newFunctionWithName:entry];
        }
        if(warming&&!function)return nil;
        ASSERT_MSG(function, "Host shader function '{}' not found", std::string(shader.entry));
        if(function&&origin)*origin=actual_origin;
        return function;
    }
    MTLFunctionConstantValues* values = [MTLFunctionConstantValues new];
    for (const H::SpecConstant& constant : shader.spec_constants) {
        if (constant.id >= count) {
            continue; // the default of the SPIR-V
        }
        u32 value = constants[constant.id];
        switch (constant.type) {
        case H::SpecConstant::Type::Bool: {
            bool flag = value != 0;
            [values setConstantValue:&flag type:MTLDataTypeBool atIndex:constant.id];
            break;
        }
        case H::SpecConstant::Type::U32:
            [values setConstantValue:&value type:MTLDataTypeUInt atIndex:constant.id];
            break;
        case H::SpecConstant::Type::I32:
            [values setConstantValue:&value type:MTLDataTypeInt atIndex:constant.id];
            break;
        case H::SpecConstant::Type::F32:
            [values setConstantValue:&value type:MTLDataTypeFloat atIndex:constant.id];
            break;
        }
    }
    NSError* error = nil;
    id<MTLLibrary> library = Library(shader, values, false, &function,&actual_origin);
    if (!function) function = [library newFunctionWithName:entry constantValues:values error:&error];
    if (!function) {
        library = Library(shader, values, true, &function,&actual_origin);
        if (!function) function = [library newFunctionWithName:entry constantValues:values error:&error];
    }
    if(warming&&!function)return nil;
    ASSERT_MSG(function, "Host shader function '{}' with constants failed: {}",
               std::string(shader.entry), ErrorText(error));
    if(function&&origin)*origin=actual_origin;
    return function;
}

id<MTLComputePipelineState> HostKernels::ComputePipeline(const H::Shader& shader,
                                                         const u32* constants, u32 count,
                                                         NSString* label, HostPso::Invocation invocation) {
    std::array<LocalLibrary::Origin,1> origins;
    id<MTLFunction> function = Function(shader, constants, count,&origins[0]);
    NSError* error = nil;
    auto* descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);
    descriptor.computeFunction=function;
    id<MTLComputePipelineState> pipeline = function?MakeCompute(descriptor,invocation,origins,&error):nil;
    if(warming&&!pipeline)return nil;
    ASSERT_MSG(pipeline, "Compute pipeline '{}' failed: {}", label.UTF8String, ErrorText(error));
    return pipeline;
}

id<MTLComputePipelineState> HostKernels::Tiling(const VideoCore::TilingDispatch& dispatch,
                                                const H::Shader*& shader_out) {
    const H::Shader& shader = TilingShader(dispatch.key.num_bits, dispatch.is_macro);
    shader_out = &shader;
    ASSERT(dispatch.num_constants <= dispatch.constants.size());
    const bool bounded = VideoCore::TilerBounds::Enabled(dispatch);
    const auto constants = VideoCore::TilerBounds::Constants(
        std::span(dispatch.constants).first(dispatch.num_constants), shader.spec_constants, bounded);
    TilingKey key{dispatch.key.num_bits, dispatch.is_macro, {}, bounded};
    // Canonicalize the actual defaults, so omitted parameters cannot collide with
    // a caller that explicitly supplies a different value for the same constant.
    std::copy_n(constants.begin(), 12, std::get<2>(key).begin());
    if (const auto it = tiling.find(key); !warming && it != tiling.end()) {
        return it->second;
    }
    NSString* label = [NSString stringWithFormat:@"tiling %@ %u %s",
                                                 dispatch.is_macro ? @"macro" : @"micro",
                                                 dispatch.key.num_bits,
                                                 dispatch.key.is_tiler ? "tiler" : "detiler"];
    LOG_INFO(Render, "Creating tiling pipeline {}", label.UTF8String);
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::Tiling;
    invocation.bits=dispatch.key.num_bits;invocation.macro=dispatch.is_macro;invocation.bounded=bounded;
    invocation.count=constants.size();invocation.provided=constants;
    id<MTLComputePipelineState> pipeline =
        ComputePipeline(shader, constants.data(), constants.size(), label,invocation);
    if(!warming)tiling.emplace(key, pipeline);
    return pipeline;
}

id<MTLComputePipelineState> HostKernels::TextureTiling(const VideoCore::TilingDispatch& dispatch, bool proxy) {
    ASSERT(dispatch.num_constants <= dispatch.constants.size());
    const auto canonical=VideoCore::TilerBounds::Constants(std::span(dispatch.constants).first(dispatch.num_constants),TilingShader(dispatch.key.num_bits,true).spec_constants,VideoCore::TilerBounds::Enabled(dispatch));
    std::array<u32,12> key_values{};std::copy_n(canonical.begin(),12,key_values.begin());
    const auto key=std::make_pair(proxy,TilingKey{dispatch.key.num_bits, true, key_values, VideoCore::TilerBounds::Enabled(dispatch)});
    if(const auto i=texture_tiling.find(key);!warming&&i!=texture_tiling.end())return i->second;
    if(!warming&&texture_tiling.size()>=32)return nil;
    const auto& shader=TilingShader(dispatch.key.num_bits,true);
    NSError* error=nil;
    MTLFunctionConstantValues* values=[MTLFunctionConstantValues new];
    for(const auto& spec:shader.spec_constants) {
        if(spec.id>=dispatch.num_constants)continue;
        if(spec.type==H::SpecConstant::Type::Bool) {
            const bool value=dispatch.constants[spec.id]!=0;
            [values setConstantValue:&value type:MTLDataTypeBool atIndex:spec.id];
        } else {
            const u32 value=dispatch.constants[spec.id];
            [values setConstantValue:&value type:MTLDataTypeUInt atIndex:spec.id];
        }
    }
    const bool bounded=VideoCore::TilerBounds::Enabled(dispatch);
    [values setConstantValue:&bounded type:MTLDataTypeBool atIndex:13];
    const u32 scale=proxy?2u:1u;[values setConstantValue:&scale type:MTLDataTypeUInt atIndex:12];
    id<MTLFunction> function=nil;
    std::array<LocalLibrary::Origin,1> origins;
    auto library=TextureTilingLibrary(shader,dispatch.key.num_bits==64,values,&function,&origins[0],&error);
    // Includes unsupported rewrite shape: retain the original nil-slot short circuit.
    if(!library){if(!warming)texture_tiling.emplace(key,nil);return nil;}
    if(!function&&library)function=[library newFunctionWithName:@"main0" constantValues:values error:&error];
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::TextureTiling;
    invocation.bits=dispatch.key.num_bits;invocation.macro=1;invocation.proxy=proxy;invocation.bounded=bounded;invocation.count=dispatch.num_constants;
    std::copy_n(dispatch.constants.begin(),dispatch.num_constants,invocation.provided.begin());
    auto* descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);descriptor.computeFunction=function;
    auto pipeline=function?MakeCompute(descriptor,invocation,origins,&error):nil;
    if(!pipeline)LOG_WARNING(Render,"Texture tiling unavailable; original staging retained: {}",ErrorText(error));
    if(!warming)texture_tiling.emplace(key,pipeline);
    return pipeline;
}

id<MTLLibrary> HostKernels::TextureTilingLibrary(const H::Shader&shader,bool half,
 MTLFunctionConstantValues*values,id<MTLFunction> __strong*function,
 LocalLibrary::Origin*origin,NSError**error){
 const auto source=TextureTilingSource(shader.msl,half);
 if(function)*function=nil;if(origin)*origin={};if(source.empty())return nil;
 return LocalLibrary::Build(dev.device,@(source.c_str()),CompileOptions(),error,
  [&](id<MTLLibrary>local){auto entry=[local newFunctionWithName:@"main0" constantValues:values error:nil];
   if(function)*function=entry;return bool(entry);},true,origin);
}
HostPso::TilingLibraryResult HostKernels::PrepareTilingLibraries(const std::function<bool()>&cancelled){
 HostPso::TilingLibraryResult result;result.items.reserve(HostPso::TilingLibraryCount);
 // The fresh headless HostKernels keeps no original runtime library/PSO slots.
 const bool old_warming=warming;warming=true;SCOPE_EXIT{warming=old_warming;};
 const auto start=std::chrono::steady_clock::now();
 const auto collect=[&](u32 bits,bool macro,bool texture){
  if(cancelled&&cancelled()){result.cancelled=true;return false;}
  if(HostSeverePressure()){result.critical=true;return false;}
  if(std::chrono::steady_clock::now()-start>std::chrono::seconds(10))return false;
  HostPso::TilingLibraryItem item;item.bits=bits;item.macro=macro;item.texture=texture;
  @autoreleasepool {try{
   const auto&shader=TilingShader(bits,macro);id<MTLFunction>function=nil;
   MTLFunctionConstantValues*values=[MTLFunctionConstantValues new];
   if(texture){
    // Original non-proxy scale; source admission only, no invented final PSO.
    const u32 scale=1;const bool bounded=false;
    [values setConstantValue:&scale type:MTLDataTypeUInt atIndex:12];
    [values setConstantValue:&bounded type:MTLDataTypeBool atIndex:13];
    NSError*error=nil;auto library=TextureTilingLibrary(shader,bits==64,values,&function,&item.origin,&error);
    item.entry_ready=bool(library&&function);
   }else{
    // Omitted constants use the defaults encoded in the original generated MSL.
    auto library=Library(shader,values,false,&function,&item.origin);
    item.entry_ready=bool(library&&function);
   }
  }catch(...){item.entry_ready=false;item.origin={};}}
  if(item.entry_ready&&item.origin.valid()&&item.origin.route==LocalLibrary::Route::LocalMetallib)++result.local_ready;
  result.items.push_back(std::move(item));return true;
 };
 for(const auto bits:{8u,16u,32u,64u,96u,128u})for(const bool macro:{false,true})
  if(!collect(bits,macro,false))return result;
 for(const auto bits:{32u,64u})if(!collect(bits,true,true))return result;
 result.complete=result.items.size()==HostPso::TilingLibraryCount&&result.local_ready==HostPso::TilingLibraryCount;
 return result;
}

void HostKernels::ConfigureFaultParser(u32 page_bits,u32 max_faults){
    fault_arguments={page_bits,max_faults};fault_known=true;fault_with_cache=false;fault_parser=nil;
}
id<MTLComputePipelineState> HostKernels::FaultParser(){
    if(!fault_parser&&fault_known){const bool ok=CreateFaultParser(fault_arguments[0],fault_arguments[1]);ASSERT_MSG(ok,"Fault parser actual creation failed");}
    return fault_parser;
}
bool HostKernels::CreateFaultParser(u32 page_bits, u32 max_faults) {
    const std::array<u32, 2> constants{page_bits, max_faults};
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::FaultParser;invocation.count=2;
    invocation.provided[0]=page_bits;invocation.provided[1]=max_faults;
    auto result=ComputePipeline(H::FAULT_BUFFER_PROCESS_COMP, constants.data(),
                                   static_cast<u32>(constants.size()), @"Fault Buffer Parser",invocation);
    if (!result) return false;
    if(!warming){fault_parser=result;fault_known=true;fault_arguments=constants;fault_with_cache=bool(pso_cache);}
    return true;
}

id<MTLComputePipelineState> HostKernels::InlineUpdate() {
    if(!warming&&inline_update_tried)return inline_update;
    const bool previous_tried=inline_update_tried;inline_update_tried=true;
    SCOPE_EXIT{if(warming)inline_update_tried=previous_tried;};
    @autoreleasepool {
      std::array<LocalLibrary::Origin,1> origins;
      NSError*error=nil;auto library=LocalLibrary::Build(dev.device,InlineUpdateSource,CompileOptions(),&error,[](id<MTLLibrary>local){return LocalLibrary::PlainEntries(local,{@"inline_update"});},true,&origins[0]);
      auto function=library?[library newFunctionWithName:@"inline_update"]:nil;
      HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::InlineUpdate;
      auto*descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);descriptor.computeFunction=function;
      auto result=function?MakeCompute(descriptor,invocation,origins,&error):nil;
      if(!warming)inline_update=result;
      if(!result)LOG_WARNING(Render,"Inline update unavailable; retaining staging copy: {}",ErrorText(error));
      return result;
    }
}
id<MTLRenderPipelineState> HostKernels::RenderInlineUpdate() {
    if(!warming&&render_inline_update_tried)return render_inline_update;
    const bool previous_tried=render_inline_update_tried;render_inline_update_tried=true;
    SCOPE_EXIT{if(warming)render_inline_update_tried=previous_tried;};
    @autoreleasepool {
      std::array<LocalLibrary::Origin,1> origins;
      NSError*error=nil;auto library=LocalLibrary::Build(dev.device,RenderInlineUpdateSource,CompileOptions(),&error,[](id<MTLLibrary>local){return LocalLibrary::PlainEntries(local,{@"update"});},true,&origins[0]);
      HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::RenderInlineUpdate;
      auto*descriptor=(MTLRenderPipelineDescriptor*)Descriptor(invocation);descriptor.vertexFunction=library?[library newFunctionWithName:@"update"]:nil;
      auto result=descriptor.vertexFunction?MakeRender(descriptor,invocation,origins,&error):nil;
      if(!warming)render_inline_update=result;
      if(!result)LOG_WARNING(Render,"Render inline update unavailable; retaining compute: {}",ErrorText(error));
      return result;
    }
}

id<MTLComputePipelineState> HostKernels::FillU32() {
    if (warming || !fill_u32) {
        NSError* error = nil;
        std::array<LocalLibrary::Origin,1> origins;
        id<MTLLibrary> library = Metal::LocalLibrary::Build(dev.device, FillSource, CompileOptions(), &error, [](id<MTLLibrary> local) { return Metal::LocalLibrary::PlainEntries(local, {@"fill_u32"}); },true,&origins[0]);
        if(warming&&!library)return nil;
        ASSERT_MSG(library, "fill_u32 did not compile: {}", ErrorText(error));
        HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::Fill;
        auto* descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);descriptor.computeFunction=[library newFunctionWithName:@"fill_u32"];
        auto result=MakeCompute(descriptor,invocation,origins,&error);
        if(warming)return result;
        fill_u32=result;
        ASSERT_MSG(fill_u32, "fill_u32 pipeline failed: {}", ErrorText(error));
    }
    return fill_u32;
}

id<MTLComputePipelineState> HostKernels::UpscaleMerge(NSError** error) {
    // The same shader, zero provided constants and CompileOptions as the previous
    // Upscaler::MergePipeline call to Function. Preserve its nullable PSO policy.
    std::array<LocalLibrary::Origin,1> origins;
    id<MTLFunction> function=Function(H::UPSCALE_MERGE_COMP,nullptr,0,&origins[0]);
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::UpscaleMerge;
    auto* descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);
    descriptor.computeFunction=function;
    return function?MakeCompute(descriptor,invocation,origins,error):nil;
}

id<MTLComputePipelineState> HostKernels::FormatConversionPipeline(bool depth,NSError** error) {
    // Preserve the original Converter's language3.1 / Safe options and nil
    // function constants. Both entry checks preserve the old local-library gate.
    LocalLibrary::Origin origin;
    auto options=CompileOptions();
    id<MTLLibrary> library=LocalLibrary::Build(dev.device,FormatConvert::KernelSource,options,error,
        [](id<MTLLibrary> local){return LocalLibrary::PlainEntries(local,{@"rgb_convert",@"depth_convert"});},true,&origin);
    if(!library)return nil;
    id<MTLFunction> function=[library newFunctionWithName:(depth?@"depth_convert":@"rgb_convert")];
    if(!function)return nil;
    HostPso::Invocation invocation{};invocation.kind=depth?HostPso::Kind::FormatDepth:HostPso::Kind::FormatRgb;
    auto* descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);
    descriptor.computeFunction=function;
    const std::array<LocalLibrary::Origin,1> origins{origin};
    return MakeCompute(descriptor,invocation,origins,error);
}

id<MTLComputePipelineState> HostKernels::CameraMotionPipeline(NSError** error) {
    // Same generated source, original Host3.1/Safe options and no provided constants.
    // The caller retains its original camera pipeline slot; warming is temporary.
    std::array<LocalLibrary::Origin,1> origins;
    id<MTLFunction> function=Function(H::CAMERA_MOTION_COMP,nullptr,0,&origins[0]);
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::CameraMotion;
    auto* descriptor=(MTLComputePipelineDescriptor*)Descriptor(invocation);
    descriptor.computeFunction=function;
    return function?MakeCompute(descriptor,invocation,origins,error):nil;
}

id<MTLRenderPipelineState> HostKernels::PostProcessPipeline(MTLPixelFormat format,NSError** error,
    id<MTLFunction> shared_vertex,const LocalLibrary::Origin* shared_origin) {
    std::array<LocalLibrary::Origin,2> origins;
    id<MTLFunction> vertex=shared_vertex;
    if(vertex){if(shared_origin)origins[0]=*shared_origin;}
    else vertex=Function(H::FS_TRI_VERT,nullptr,0,&origins[0]);
    id<MTLFunction> fragment=Function(H::POST_PROCESS_FRAG,nullptr,0,&origins[1]);
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::PostProcess;invocation.format=u32(format);
    auto* descriptor=(MTLRenderPipelineDescriptor*)Descriptor(invocation);
    descriptor.vertexFunction=vertex;descriptor.fragmentFunction=fragment;
    return vertex&&fragment?MakeRender(descriptor,invocation,origins,error):nil;
}

id<MTLRenderPipelineState> HostKernels::MsCopyPipeline(u32 samples, MTLPixelFormat format,
                                                       bool src_msaa) {
    const auto key = std::make_tuple(samples, static_cast<u32>(format), src_msaa);
    if (const auto it = ms_copy.find(key); !warming && it != ms_copy.end()) {
        return it->second;
    }
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::MsCopy;invocation.samples=samples;invocation.format=u32(format);invocation.src_msaa=src_msaa;
    auto* descriptor=(MTLRenderPipelineDescriptor*)Descriptor(invocation);
    std::array<LocalLibrary::Origin,2> origins;
    descriptor.vertexFunction = Function(H::FS_TRI_VERT, nullptr, 0,&origins[0]);
    descriptor.fragmentFunction =
        Function(src_msaa ? H::MS_IMAGE_BLIT_MSAA_FRAG : H::MS_IMAGE_BLIT_FRAG, nullptr, 0,&origins[1]);
    NSError* error = nil;
    id<MTLRenderPipelineState> pipeline = MakeRender(descriptor,invocation,origins,&error);
    if(warming&&!pipeline)return nil;
    ASSERT_MSG(pipeline, "MS copy pipeline failed: {}", ErrorText(error));
    if(!warming)ms_copy.emplace(key, pipeline);
    return pipeline;
}

id<MTLRenderPipelineState> HostKernels::MsDepthPipeline(u32 samples, MTLPixelFormat format) {
    const auto key = std::make_pair(samples, static_cast<u32>(format));
    if (const auto it = ms_depth.find(key); !warming && it != ms_depth.end()) {
        return it->second;
    }
    HostPso::Invocation invocation{};invocation.kind=HostPso::Kind::MsDepth;invocation.samples=samples;invocation.format=u32(format);
    auto* descriptor=(MTLRenderPipelineDescriptor*)Descriptor(invocation);
    std::array<LocalLibrary::Origin,2> origins;
    descriptor.vertexFunction = Function(H::FS_TRI_VERT, nullptr, 0,&origins[0]);
    descriptor.fragmentFunction = Function(H::COLOR_TO_MS_DEPTH_FRAG, nullptr, 0,&origins[1]);
    NSError* error = nil;
    id<MTLRenderPipelineState> pipeline = MakeRender(descriptor,invocation,origins,&error);
    if(warming&&!pipeline)return nil;
    ASSERT_MSG(pipeline, "Color to MS depth pipeline failed: {}", ErrorText(error));
    if(!warming)ms_depth.emplace(key, pipeline);
    return pipeline;
}

} // namespace Metal
