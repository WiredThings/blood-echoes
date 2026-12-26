// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <cstdint>

namespace BbStagingIdle {
// Keep small, frequently reused pools warm. Above this per-type allowance
// cold staging may shed its backing store without losing the ring slot.
inline constexpr std::uint64_t WarmBytes = 32ull << 20;
inline constexpr std::uint64_t BurstFrames = 120;
inline constexpr std::uint64_t UsualFrames = 3000;

constexpr bool Expired(std::uint64_t age, std::uint64_t backed, bool held) {
    return !held && (age >= UsualFrames || (backed > WarmBytes && age >= BurstFrames));
}
} // namespace BbStagingIdle
