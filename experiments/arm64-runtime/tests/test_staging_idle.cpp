// SPDX-License-Identifier: GPL-2.0-or-later
#include "../vendor/metal_api/shadps4/video_core/renderer_metal/bb_staging_idle.h"
using namespace BbStagingIdle;
static_assert(!Expired(BurstFrames - 1, WarmBytes + 1, false));
static_assert(Expired(BurstFrames, WarmBytes + 1, false));
static_assert(!Expired(BurstFrames, WarmBytes, false));
static_assert(!Expired(UsualFrames - 1, WarmBytes, false));
static_assert(Expired(UsualFrames, 1, false));
static_assert(!Expired(UsualFrames, WarmBytes + 1, true));
static_assert(!Expired(BurstFrames, WarmBytes + 1, true));
int main() {}
