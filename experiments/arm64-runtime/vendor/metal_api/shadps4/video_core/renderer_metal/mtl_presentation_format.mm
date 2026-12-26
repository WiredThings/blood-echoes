// SPDX-License-Identifier: GPL-2.0-or-later
#include "video_core/renderer_metal/mtl_presentation_format.h"

namespace Metal {
u32 PresentationFrameFormat() noexcept { return static_cast<u32>(PresentationPixelFormat); }
} // namespace Metal
