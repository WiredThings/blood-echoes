// SPDX-License-Identifier: GPL-2.0-or-later
// Geometry pass-through shader generation shared by preparation and rendering.

#import <Metal/Metal.h>

#include <fmt/format.h>

#include "common/logging/log.h"
#include "video_core/renderer_metal/mtl_device_impl.h"
#include "video_core/renderer_metal/mtl_geometry.h"
#include "video_core/renderer_metal/mtl_local_library.h"

namespace Metal::Geometry {

namespace {

const char* ScalarName(ScalarType type) {
    switch (type) {
    case ScalarType::Int:
        return "int";
    case ScalarType::Uint:
        return "uint";
    default:
        return "float";
    }
}

} // namespace

std::string PassThroughSource(const GeometryInfo& info, std::span<const StageInput> fs_inputs,
                              bool clip_minus_w_to_w, std::string& error) {
    const u32 stride_words = info.RecordStride() / 4;
    std::string members, body;
    for (const StageInput& input : fs_inputs) {
        if (input.type == ScalarType::Other || input.components < 1 || input.components > 4) {
            error = fmt::format("fragment input at location {} has a type the pass-through "
                                "function cannot declare",
                                input.location);
            return {};
        }
        const char* scalar = ScalarName(input.type);
        const std::string type =
            input.components == 1 ? scalar : fmt::format("{}{}", scalar, input.components);
        members += fmt::format("    {} locn{} [[user(locn{})]];\n", type, input.location,
                               input.location);
        // The geometry shader's slot for the location, if it writes one.
        const GeometryVarying* varying = nullptr;
        u32 slot = 0;
        for (u32 i = 0; i < info.varyings.size(); ++i) {
            if (info.varyings[i].location == input.location) {
                varying = &info.varyings[i];
                slot = i + 1;
            }
        }
        std::string value;
        for (u32 j = 0; j < input.components; ++j) {
            if (j) {
                value += ", ";
            }
            if (varying && j < varying->components) {
                value += fmt::format("as_type<{}>(r[{}])", scalar, slot * 4 + j);
            } else {
                value += fmt::format("{}(0)", scalar);
            }
        }
        body += fmt::format("    o.locn{} = {}({});\n", input.location,
                            input.components == 1 ? scalar : type, value);
    }
    std::string source = "#include <metal_stdlib>\nusing namespace metal;\n\n";
    source += "struct GsOut {\n    float4 position [[position]];\n" + members + "};\n\n";
    source += fmt::format("vertex GsOut bb_gs_pass(uint vid [[vertex_id]],\n"
                          "                      const device uint* records [[buffer(0)]]) {{\n"
                          "    const device uint* r = records + ulong(vid) * {}ul;\n"
                          "    GsOut o;\n"
                          "    float4 p = as_type<float4>(uint4(r[0], r[1], r[2], r[3]));\n",
                          stride_words);
    if (clip_minus_w_to_w) {
        // ConvertDepthMode of the recompiler (emit_spirv_special.cpp), for stages it does not
        // run in.
        source += "    p.z = (p.z + p.w) * 0.5f;\n";
    }
    source += "    o.position = p;\n" + body + "    return o;\n}\n";
    return source;
}

PassThroughCache::PassThroughCache(Device& device_) : device{device_} {}

PassThroughCache::~PassThroughCache() = default;

const CompiledShader* PassThroughCache::Get(const GeometryInfo& info,
                                            std::span<const StageInput> fs_inputs,
                                            bool clip_minus_w_to_w, std::string& error) {
    const std::string source = PassThroughSource(info, fs_inputs, clip_minus_w_to_w, error);
    if (source.empty()) {
        return nullptr;
    }
    std::scoped_lock lock{mutex};
    if (const auto it = entries.find(source); it != entries.end()) {
        error = it->second.error;
        return it->second.shader.get();
    }
    Entry& entry = entries[source];
    @autoreleasepool {
        id<MTLDevice> mtl_device = device.GetImpl().device;
        MTLCompileOptions* options = [MTLCompileOptions new];
        options.languageVersion = MTLLanguageVersion3_1;
        if (@available(macOS 15.0, *)) {
            options.mathMode = MTLMathModeSafe;
        } else {
            options.fastMathEnabled = NO;
        }
        NSError* ns_error = nil;
        Metal::LocalLibrary::Origin successful_origin;
        id<MTLLibrary> library =
            Metal::LocalLibrary::Build(mtl_device, [NSString stringWithUTF8String:source.c_str()], options, &ns_error, [](id<MTLLibrary> local) { return Metal::LocalLibrary::PlainEntries(local, {@"bb_gs_pass"}); }, true, &successful_origin);
        id<MTLFunction> function =
            library ? [library newFunctionWithName:@"bb_gs_pass"] : nil;
        if (!function) {
            entry.error = fmt::format("pass-through function: {}",
                                      ns_error ? ns_error.localizedDescription.UTF8String
                                               : "function missing");
            LOG_ERROR(Render, "Metal: {}\n{}", entry.error, source);
        } else {
            library.label = @"bbport geometry pass-through";
            auto shader = std::make_unique<CompiledShader>();
            shader->stage = ShaderStage::Vertex;
            shader->entry = "bb_gs_pass";
            shader->bindings.push_back({~0u, ~0u, ShaderBinding::Kind::PushConstants,
                                        kPushConstantBuffer, 1});
            shader->uses_push_constants = false; // buffer 0 holds the records
            shader->num_buffers = 1;
            shader->library = (__bridge_retained void*)library;
            shader->function = (__bridge_retained void*)function;
            shader->persistent_identity=CaptureSuccessfulFunctionIdentity((__bridge void*)mtl_device,
                (__bridge void*)options,successful_origin,*shader);
            entry.shader = std::move(shader);
        }
    }
    error = entry.error;
    return entry.shader.get();
}

} // namespace Metal::Geometry
