// SPDX-License-Identifier: GPL-2.0-or-later
// Runtime encoder and exact-export dispatch for Metal host kernels.

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <format>
#include <memory>
#include <thread>

#include "bb_tiler_bounds.h"
#include "common/assert.h"
#include "video_core/frame_capture.h"
#include "video_core/host_shaders_msl/fault_buffer_process_comp_msl.h"
#include "video_core/renderer_metal/mtl_runtime_impl.h"
#include "video_core/renderer_metal/mtl_scene_targets.h"
#include "video_core/texture_cache/tile_manager.h"

namespace Metal {
namespace H = HostShaders;

void HostKernels::CopyBetweenMsImages(id<MTLTexture> src, id<MTLTexture> dst, u32 samples,
                                      bool src_msaa) {
    id<MTLRenderPipelineState> pipeline = MsCopyPipeline(samples, dst.pixelFormat, src_msaa);
    // The triangle covers every sample of the target: nothing to load.
    MTLRenderPassDescriptor* pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = dst;
    pass.colorAttachments[0].loadAction = MTLLoadActionDontCare;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    scheduler.HostRenderEncoder((__bridge const void*)pass);
    id<MTLRenderCommandEncoder> render = scheduler.GetImpl().render;
    [render setRenderPipelineState:pipeline];
    [render setFragmentTexture:src atIndex:0];
    [render setViewport:MTLViewport{0, 0, double(dst.width), double(dst.height), 0, 1}];
    [render drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    scheduler.EndRendering();
}

void HostKernels::ColorToMsDepth(id<MTLTexture> src, id<MTLTexture> dst) {
    id<MTLRenderPipelineState> pipeline = MsDepthPipeline(static_cast<u32>(dst.sampleCount),
                                                          dst.pixelFormat);
    if (!depth_always_write) {
        MTLDepthStencilDescriptor* descriptor = [MTLDepthStencilDescriptor new];
        descriptor.depthCompareFunction = MTLCompareFunctionAlways;
        descriptor.depthWriteEnabled = YES;
        depth_always_write = [dev.device newDepthStencilStateWithDescriptor:descriptor];
    }
    MTLRenderPassDescriptor* pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.depthAttachment.texture = dst;
    pass.depthAttachment.loadAction = MTLLoadActionClear;
    pass.depthAttachment.clearDepth = 1.0;
    pass.depthAttachment.storeAction = MTLStoreActionStore;
    scheduler.HostRenderEncoder((__bridge const void*)pass);
    id<MTLRenderCommandEncoder> render = scheduler.GetImpl().render;
    [render setRenderPipelineState:pipeline];
    [render setDepthStencilState:depth_always_write];
    [render setFragmentTexture:src atIndex:0];
    [render setViewport:MTLViewport{0, 0, double(dst.width), double(dst.height), 0, 1}];
    [render drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    scheduler.EndRendering();
}

// ---- Runtime: the kernels behind the CacheBackend ------------------------------------------

void Runtime::DispatchTiling(const VideoCore::TilingDispatch& dispatch) {
    if (dispatch.group_count_x == 0) {
        return;
    }
    const H::Shader* shader = nullptr;
    id<MTLComputePipelineState> pipeline = impl->kernels.Tiling(dispatch, shader);
    const u32 tiled_slot = HostKernels::BufferSlot(*shader, 0);
    const u32 linear_slot = HostKernels::BufferSlot(*shader, 1);
    const u32 params_slot = HostKernels::BufferSlot(*shader, 2);
    scheduler.ComputeEncoder(__func__, true);
    id<MTLComputeCommandEncoder> compute = impl->sched.compute;
    [compute setComputePipelineState:pipeline];
    [compute setBuffer:NativeBuffer(*dispatch.tiled.buffer)
                offset:dispatch.tiled.offset
               atIndex:tiled_slot];
    [compute setBuffer:NativeBuffer(*dispatch.linear.buffer)
                offset:dispatch.linear.offset
               atIndex:linear_slot];
    [compute setBuffer:NativeBuffer(*dispatch.params.buffer)
                offset:dispatch.params.offset
               atIndex:params_slot];
    [compute dispatchThreadgroups:MTLSizeMake(dispatch.group_count_x, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(shader->local_size[0], 1, 1)];
}

bool Runtime::DownloadTiledImage(VideoCore::Image* image, const VideoCore::TilingDispatch& dispatch) {
    static const bool enabled=[] {const char* v=std::getenv("BB_MTL_TEXTURE_TILING");return v&&v[0]=='1';}();
    if(!enabled || !image || !image->backing || !dispatch.is_macro ||
       !dispatch.key.is_tiler || (dispatch.key.num_bits!=32 && dispatch.key.num_bits!=64) || dispatch.key.num_samples!=1 ||
       dispatch.num_constants!=12 || dispatch.constants[3]!=1 || dispatch.group_count_x==0 ||
       !dispatch.tiled.buffer || !dispatch.params.buffer)return false;
    const auto& info=image->info;
    static const bool half_enabled=[] {const char* v=std::getenv("BB_MTL_TEXTURE_TILING_HALF");return v&&v[0]=='1';}();
    const bool half=info.pixel_format==vk::Format::eR16G16B16A16Sfloat;
    // Native RGBA16F uses an exact bitcast of texture2d<half>. All other formats,
    // arrays, mip chains and padded linear rows retain the original path.
    if(!((!half && info.pixel_format==vk::Format::eR8G8B8A8Unorm && dispatch.key.num_bits==32) ||
         (half && half_enabled && dispatch.key.num_bits==64)) || info.num_samples!=1 ||
       info.resources.levels!=1 || info.resources.layers!=1 || info.size.depth!=1 ||
       info.pitch!=info.size.width || info.mips_layout[0].pitch!=info.size.width ||
       info.size.width%8!=0 || image->backing->num_samples!=1 ||
       dispatch.tiled.offset>dispatch.tiled.buffer->SizeBytes() ||
       info.guest_size>dispatch.tiled.buffer->SizeBytes()-dispatch.tiled.offset ||
       dispatch.tiled.range<info.guest_size)return false;
    auto source=NativeTexture(*image);
    if(source.pixelFormat!=(half?MTLPixelFormatRGBA16Float:MTLPixelFormatRGBA8Unorm) || source.textureType!=MTLTextureType2D ||
       source.sampleCount!=1 || source.mipmapLevelCount!=1 || source.arrayLength!=1 ||
       source.width!=info.size.width || source.height!=info.size.height || source.buffer ||
       !(source.usage&MTLTextureUsageShaderRead))return false;
    BeforeImageAccess();
    const void* proxy=scene_targets?scene_targets->ExistingTilingProxy(*image):nullptr;
    auto pipeline=impl->kernels.TextureTiling(dispatch,proxy!=nullptr);if(!pipeline)return false;
    // Resolve reduced proxies exactly as the old DownloadImage did before reading native data.
    bool flush=false;
    if(proxy) source=(__bridge id<MTLTexture>)proxy; // native remains dirty until a real native reader
    else flush=Transit(image,vk::ImageLayout::eShaderReadOnlyOptimal,
                       vk::PipelineStageFlagBits2::eComputeShader,vk::AccessFlagBits2::eShaderRead);
    flush|=IsBufferAccessed(dispatch.tiled.buffer,dispatch.tiled.offset,info.guest_size,true);
    if(flush)FlushBarriers();
    scheduler.ComputeEncoder("Texture to guest tiling", true);
    auto compute=impl->sched.compute;
    [compute setComputePipelineState:pipeline];
    [compute setTexture:source atIndex:0];
    [compute setBuffer:NativeBuffer(*dispatch.tiled.buffer) offset:dispatch.tiled.offset atIndex:1];
    [compute setBuffer:NativeBuffer(*dispatch.params.buffer) offset:dispatch.params.offset atIndex:3];
    [compute dispatchThreadgroups:MTLSizeMake(dispatch.group_count_x,1,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];
    AccessBuffer(dispatch.tiled.buffer,dispatch.tiled.offset,info.guest_size,
                 vk::PipelineStageFlagBits2::eComputeShader,vk::AccessFlagBits2::eShaderWrite);
    if(VideoCore::FrameCapture::NativeRecording())
        VideoCore::FrameCapture::Native(std::format("{{\"op\":\"texture_tiling\",\"queue\":{},\"bits\":{},\"proxy\":{},\"width\":{},\"height\":{},\"linear_bytes\":{}}}",(uintptr_t)&scheduler,dispatch.key.num_bits,proxy!=nullptr,info.size.width,info.size.height,info.guest_size));
    static u64 count=0,bytes=0,proxies=0;++count;bytes+=info.guest_size;proxies+=proxy!=nullptr;
    if(count==1 || count%600==0)std::printf("Metal texture tiling: copies=%llu linear-staging-avoided=%llu bytes proxy-resolves-avoided=%llu; exact RGBA8/half-bit reads, original tiled addresses\n",(unsigned long long)count,(unsigned long long)bytes,(unsigned long long)proxies);
    return true;
}

void Runtime::CreateFaultParser(u32 page_bits, u32 max_faults) {
    impl->kernels.ConfigureFaultParser(page_bits, max_faults);
}

void Runtime::ParseFaultBuffer(const VideoCore::FaultParseDispatch& dispatch) {
    id<MTLComputePipelineState> pipeline = impl->kernels.FaultParser();
    ASSERT_MSG(pipeline, "ParseFaultBuffer before CreateFaultParser");
    if (dispatch.group_count_x == 0) {
        return;
    }
    const auto& shader = H::FAULT_BUFFER_PROCESS_COMP;
    scheduler.ComputeEncoder(__func__, true);
    // The game's shaders wrote the fault buffer through its device address, which Metal does not
    // track: order the parser after them (the barrier also waits for the earlier encoders).
    scheduler.MemoryBarrier();
    id<MTLComputeCommandEncoder> compute = impl->sched.compute;
    [compute setComputePipelineState:pipeline];
    [compute setBuffer:NativeBuffer(*dispatch.fault_buffer)
                offset:0
               atIndex:HostKernels::BufferSlot(shader, 0)];
    [compute setBuffer:NativeBuffer(*dispatch.download.buffer)
                offset:dispatch.download.offset
               atIndex:HostKernels::BufferSlot(shader, 1)];
    [compute dispatchThreadgroups:MTLSizeMake(dispatch.group_count_x, 1, 1)
            threadsPerThreadgroup:MTLSizeMake(shader.local_size[0], 1, 1)];
    // And everything after the parser (its zeroed bitmap, the list): the next encoder waits for
    // this one.
    scheduler.EndEncoder();
    scheduler.MemoryBarrier();
}

} // namespace Metal

namespace Metal {
struct Runtime::ExactExportOwner {
    std::mutex gate;
    Runtime* runtime{};
    std::atomic<u64> epoch{0};
    explicit ExactExportOwner(Runtime* r):runtime(r){}
};
struct Runtime::ExportAttemptToken final : VideoCore::ExactImageExportAttempt {
    std::shared_ptr<ExactExportOwner> owner;
    u64 tick{},epoch{};
    bool consumed{};
    ExportAttemptToken(std::shared_ptr<ExactExportOwner> o,u64 t)
        :owner(std::move(o)),tick(t),epoch(owner->epoch.load(std::memory_order_acquire)){}
    const void* OwnerCookie() const noexcept override {return owner.get();}
};
struct Runtime::PreparedExportState {
    Scheduler::PreparedComputeStamp stamp{};
    u64 owner_epoch{},uid{},write_epoch{};
    u64 raw_offset{},linear_offset{},params_offset{};
    u32 groups{},tiled_slot{},linear_slot{},params_slot{},threads{};
    id<MTLComputePipelineState> pipeline=nil;
    id<MTLBuffer> raw=nil,linear=nil,params=nil;
    id<MTLTexture> texture=nil;
    id<MTLComputeCommandEncoder> encoder=nil;
    // No Image*, StreamBuffer*, Buffer* or Runtime* survives preparation.
};
class Runtime::ExactExportToken final : public VideoCore::PreparedExactImageExport {
    std::weak_ptr<ExactExportOwner> owner;
    std::weak_ptr<PreparedExportState> state;
    std::atomic<bool> consumed{false};
public:
    ExactExportToken(const std::shared_ptr<ExactExportOwner>& o,
                    const std::shared_ptr<PreparedExportState>& s):owner(o),state(s){}
    ~ExactExportToken() override {
        const auto o=owner.lock();const auto s=state.lock();
        if(!o||!s||!s->stamp.epoch)return;
        std::unique_lock lk{o->gate,std::try_to_lock};
        if(lk.owns_lock()&&o->runtime)o->runtime->scheduler.CancelPreparedCompute(s->stamp);
    }
    VideoCore::ExactImageExportResult Record() noexcept override {
        using R=VideoCore::ExactImageExportResult;
        if(consumed.exchange(true,std::memory_order_acq_rel))return R::Consumed;
        const auto o=owner.lock();const auto s=state.lock();
        if(!o||!s)return R::Stale;
        // No blocking acquisition in Record. Shutdown holds the same gate before
        // nulling runtime and touching scheduler/fields, preventing owner UAF.
        std::unique_lock lk{o->gate,std::try_to_lock};
        if(!lk.owns_lock()||!o->runtime)return R::Stale;
        return o->runtime->RecordExactExport(*s,*o);
    }
};
std::unique_ptr<VideoCore::ExactImageExportAttempt> Runtime::ClaimExactImageExportAttempt() {
    const u64 tick=CurrentTick();
    auto prior=exact_export_attempt_tick.load(std::memory_order_acquire);
    do {if(prior>=tick)return {};} while(!exact_export_attempt_tick.compare_exchange_weak(
        prior,tick,std::memory_order_acq_rel,std::memory_order_acquire));
    // The attempt is already spent before all validation, hooks and allocations.
    auto owner=std::atomic_load_explicit(&exact_export_owner,std::memory_order_acquire);
    if(!owner) {
        auto fresh=std::make_shared<ExactExportOwner>(this);
        std::shared_ptr<ExactExportOwner> empty;
        if(std::atomic_compare_exchange_strong_explicit(&exact_export_owner,&empty,fresh,std::memory_order_acq_rel,std::memory_order_acquire))owner=std::move(fresh);
        else owner=std::move(empty);
    }
    return std::make_unique<ExportAttemptToken>(std::move(owner),tick);
}
void Runtime::InvalidateExactExports() noexcept {
    if(const auto owner=std::atomic_load_explicit(&exact_export_owner,std::memory_order_acquire))
        owner->epoch.fetch_add(1,std::memory_order_acq_rel);
}
void Runtime::InvalidatePreparedImageExport(u64) noexcept {InvalidateExactExports();}
void Runtime::CloseExactExportOwner() noexcept {
    if(const auto owner=std::atomic_load_explicit(&exact_export_owner,std::memory_order_acquire)) {
        std::scoped_lock lk{owner->gate};
        owner->runtime=nullptr;
        owner->epoch.fetch_add(1,std::memory_order_acq_rel);
    }
}
bool Runtime::CanPrepareExactImageExport(const VideoCore::Image& image) const {
    static const bool enabled=[] {const auto* e=std::getenv("BB_ARM_TILER_BOUNDS");
        return e && std::strcmp(e,"1")==0;}();
    if(!enabled || scheduler.HasPreparedCompute() || VideoCore::FrameCapture::NativeRecording() ||
       !image.backing || !image.SafeToDownload() || False(image.flags&VideoCore::ImageFlagBits::Registered) ||
       image.scene_proxy || image.depth_id || image.usage.render_target || image.usage.depth_target ||
       image.usage.vo_surface || image.usage.storage || image.binding.is_bound || image.binding.is_target ||
       image.binding.needs_rebind || image.binding.force_general || image.info.num_samples!=1 ||
       image.info.num_bits!=32 || !image.info.props.is_tiled || image.info.props.is_block ||
       image.info.props.is_volume || image.info.props.is_depth || image.info.props.has_stencil ||
       !image.info.guest_size || image.info.guest_size>(8ull<<20) ||
       image.info.pixel_format!=vk::Format::eR8G8B8A8Unorm || !image.info.resources.levels ||
       image.info.resources.levels>16 || !image.info.resources.layers || image.info.resources.layers>4 ||
       image.backing->retired || image.backing->num_samples!=1 ||
       image.backing->image.image_ci.format!=vk::Format::eR8G8B8A8Unorm)return false;
    const auto native=NativeTexture(image);
    return native&&native.pixelFormat==MTLPixelFormatRGBA8Unorm&&native.sampleCount==1&&
        (native.textureType==MTLTextureType2D||native.textureType==MTLTextureType2DArray)&&
        native.width==image.info.size.width&&native.height==image.info.size.height&&
        native.mipmapLevelCount==image.info.resources.levels&&native.arrayLength==image.info.resources.layers&&
        !native.buffer&&!native.parentTexture&&!native.iosurface&&!native.heap;
}
std::unique_ptr<VideoCore::PreparedExactImageExport> Runtime::PrepareExactImageExport(
    std::unique_ptr<VideoCore::ExactImageExportAttempt> generic,VideoCore::Image* image,
    const VideoCore::Buffer* raw,u64 raw_offset,std::span<const vk::BufferImageCopy> copies,
    std::span<const u8> parameter_bytes,const std::function<void()>& release_input_lease) {
    const auto owner=std::atomic_load_explicit(&exact_export_owner,std::memory_order_acquire);
    if(!generic||!owner||generic->OwnerCookie()!=owner.get())return {};
    auto& attempt=static_cast<ExportAttemptToken&>(*generic);
    if(attempt.consumed||attempt.tick!=CurrentTick())return {};
    attempt.consumed=true;
    std::unique_lock owner_lock{owner->gate}; // preparation may block; never a guest payload lock
    if(owner->runtime!=this||owner->epoch.load(std::memory_order_acquire)!=attempt.epoch||
       !image||!raw||!CanPrepareExactImageExport(*image))return {};
    // Freeze native ownership and scalar metadata while input references are valid.
    // Nothing below the first hook dereferences any caller cache slot again.
    const auto info=image->info;
    auto state=std::make_shared<PreparedExportState>();
    state->uid=image->image_uid;state->texture=NativeTexture(*image);state->raw=NativeBuffer(*raw);
    state->raw_offset=raw_offset;state->owner_epoch=attempt.epoch;
    const auto bytes=info.guest_size;
    if(!state->raw||raw_offset>raw->SizeBytes()||bytes>raw->SizeBytes()-raw_offset||
       raw_offset>state->raw.length||bytes>state->raw.length-raw_offset||
       copies.size()!=info.resources.levels||parameter_bytes.size()!=652)return {};
    VideoCore::TilerBounds::ParamsV1 bounds{
        VideoCore::TileManager::MakeTilingInfo(info,info.resources.levels)};
    if(!VideoCore::TilerBounds::Describe(info,copies,bounds)||
       std::memcmp(&bounds,parameter_bytes.data(),sizeof(bounds)))return {};
    const auto unchanged=[&]{return CurrentTick()==attempt.tick&&
        owner->epoch.load(std::memory_order_acquire)==attempt.epoch;};
    // All caller slot/native/scalar reads are finished. Drop the caller cache
    // lock before any hook, pool/driver work or pipeline compilation.
    if(release_input_lease)release_input_lease();
    // Drain all callbacks/replay/tails BEFORE allocating private pool ranges.
    BeforeImageAccess();
    if(!unchanged())return {};
    FlushBarriers();
    if(!unchanged())return {};
    scheduler.BeginOrderedHostCompute("Exact export cold preparation");
    if(!unchanged())return {};
    exact_export_pool_requests.fetch_add(1,std::memory_order_relaxed);
    const auto params=StagingRequest(sizeof(bounds),VideoCore::MemoryType::HostUncached,
                                     Limits().uniform_min_alignment);
    if(!unchanged()||!params.buffer||!params.mapped)return {};
    std::memcpy(params.mapped,&bounds,sizeof(bounds));params.Flush();
    exact_export_pool_requests.fetch_add(1,std::memory_order_relaxed);
    const auto linear=StagingRequest(bytes,VideoCore::MemoryType::DeviceLocal);
    if(!unchanged()||!linear.buffer)return {};
    state->params=NativeBuffer(*params.buffer);state->linear=NativeBuffer(*linear.buffer);
    state->params_offset=params.offset;state->linear_offset=linear.offset;
    if(!state->params||!state->linear||state->raw==state->params||state->raw==state->linear||
       params.offset>state->params.length||652>state->params.length-params.offset||
       linear.offset>state->linear.length||bytes>state->linear.length-linear.offset)return {};
    // HostKernels::Tiling uses only value keys/ranges, not Buffer pointers.
    const auto dispatch=VideoCore::TileManager::MakeDispatch(info,true,
        {nullptr,raw_offset,bytes},{nullptr,linear.offset,bytes},{nullptr,params.offset,652});
    const HostShaders::Shader* shader=nullptr;
    state->pipeline=impl->kernels.Tiling(dispatch,shader);
    if(!unchanged()||!state->pipeline||!shader)return {};
    state->groups=dispatch.group_count_x;state->threads=shader->local_size[0];
    state->tiled_slot=HostKernels::BufferSlot(*shader,0);
    state->linear_slot=HostKernels::BufferSlot(*shader,1);
    state->params_slot=HostKernels::BufferSlot(*shader,2);
    std::array<vk::BufferImageCopy,16> snapshot_copies{};
    std::copy(copies.begin(),copies.end(),snapshot_copies.begin());
    for(auto& c:std::span(snapshot_copies).first(copies.size()))c.bufferOffset+=linear.offset;
    PrepareExactSnapshot((__bridge const void*)state->texture,(__bridge const void*)state->linear,
                          std::span(snapshot_copies).first(copies.size()));
    if(!unchanged())return {};
    state->encoder=scheduler.GetImpl().compute;
    if(!state->encoder)return {};
    // Only deferred scheduler ownership keeps resources through this tick. An
    // escaped token holds weak state, so it cannot retain old snapshot pools forever.
    scheduler.DeferOperation([state]{(void)state;});
    state->write_epoch=buffer_write_epoch;
    auto token=std::make_unique<ExactExportToken>(owner,state);
    const auto stamp=scheduler.ArmPreparedCompute();
    if(!stamp||!unchanged())return {};
    state->stamp=*stamp;
    return token;
}
VideoCore::ExactImageExportResult Runtime::RecordExactExport(
    PreparedExportState& s,ExactExportOwner& owner) noexcept {
    using R=VideoCore::ExactImageExportResult;
    const auto stale=[&]{scheduler.CancelPreparedCompute(s.stamp);return R::Stale;};
    // Native strong refs + scalar values only. No caller Image/StreamBuffer/
    // Buffer slot is read even when it has already been destroyed/reused.
    if(owner.runtime!=this||owner.epoch.load(std::memory_order_acquire)!=s.owner_epoch||
       buffer_write_epoch!=s.write_epoch||
       CurrentTick()!=s.stamp.tick||std::this_thread::get_id()!=s.stamp.thread||
       VideoCore::FrameCapture::NativeRecording())return stale();
    if(!scheduler.ConsumePreparedCompute(s.stamp))return stale();
    const auto compute=s.encoder;
    [compute setComputePipelineState:s.pipeline];
    [compute setBuffer:s.raw offset:s.raw_offset atIndex:s.tiled_slot];
    [compute setBuffer:s.linear offset:s.linear_offset atIndex:s.linear_slot];
    [compute setBuffer:s.params offset:s.params_offset atIndex:s.params_slot];
    [compute dispatchThreadgroups:MTLSizeMake(s.groups,1,1)
            threadsPerThreadgroup:MTLSizeMake(s.threads,1,1)];
    [compute memoryBarrierWithScope:MTLBarrierScopeBuffers|MTLBarrierScopeTextures];
    ++buffer_write_epoch;global_write=true;memory_pending=true;
    return R::Recorded;
}
} // namespace Metal
