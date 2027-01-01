// SPDX-License-Identifier: GPL-2.0-or-later
// Local coverage of bbport 16859f3 and the split descriptor loads in our Metal path.
#include <cassert>
#include <cstring>
#include <limits>
#include "shader_recompiler/info.h"

int main() {
    Shader::Info info{};
    info.flattened_ud_buf.assign(9, 0x12345678);
    using Words = std::array<u32, 8>;
    const Words zero{};
    const auto full = info.ReadUdSharp<Words>(1);
    assert(full.front() == 0x12345678 && full.back() == 0x12345678);
    assert(info.ReadUdSharp<Words>(2) == zero);
    assert(info.ReadUdSharp<Words>(std::numeric_limits<u32>::max()) == zero);
    assert(info.ReadUdSharp<u64>(1) == 0x1234567812345678ULL);

    // Keep a larger live buffer while a shorter snapshot is selected.
    const u32 saved[] = {1, 2, 3, 4};
    Shader::Info::ud_snapshots[0] = {&info, nullptr, 0, saved, 4, 0};
    Shader::Info::num_ud_snapshots = 1;
    assert(info.ReadUdSharp<Words>(0) == zero);
    assert(info.ReadUdSharp<u32>(3) == 4);
    Shader::ImageResource image{};
    image.sharp_fetch.load_mask = 0xff;
    image.sharp_fetch.offsets = {0, 1, 2, 3, 4, 5, 6, 7};
    AmdGpu::Image out{};
    out.width = 31;
    assert(!image.Fetch(info.FlatUserData(), &out) && out.width == 31);
    image.is_r128 = true;
    assert(image.Fetch(info.FlatUserData(), &out));
    assert(std::memcmp(&out, saved, sizeof(saved)) == 0);
    image.sharp_fetch.offsets[3] = Shader::UNKNOWN_LOCATION;
    assert(!image.Fetch(info.FlatUserData(), &out));
    Shader::SamplerResource sampler{};
    sampler.sharp_fetch.immediates[0] = 0x600;
    sampler.post_op = Shader::SharpFetchPostOp::DisableAnisoIfSingleLod;
    sampler.post_op_tsharp_dw3_off = 4;
    const auto actual = sampler.GetSharp(info);
    assert(std::memcmp(&actual, sampler.sharp_fetch.immediates.data(), sizeof(actual)) == 0);
    Shader::Info::num_ud_snapshots = 0;
    info.flattened_ud_buf.clear();
    assert(info.ReadUdSharp<Words>(0) == zero);
    assert(!image.Fetch(info.FlatUserData(), &out));
    Shader::SharpFetch<Words> literal{};
    literal.immediates = full;
    Words copied{};
    assert(literal.Fetch({}, &copied) && copied == full);
}
