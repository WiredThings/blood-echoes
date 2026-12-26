// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include "common/types.h"

#if defined(__OBJC__)
#import <Metal/MTLPixelFormat.h>
#endif

namespace Metal {
// The frame textures and CAMetalLayer share the gamma-encoded SDR format.
#if defined(__OBJC__)
inline constexpr MTLPixelFormat PresentationPixelFormat = MTLPixelFormatBGRA8Unorm;
#endif

// Shared with fixed PSO preparation, with no presenter or rasterizer dependency.
u32 PresentationFrameFormat() noexcept;
} // namespace Metal
