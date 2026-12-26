// SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <fmt/format.h>
#include "video_core/pipeline_cache_core.h"

namespace VideoCore {

std::string PipelineCacheCore::GetShaderName(Shader::HwStage stage, u64 hash,
                                             std::optional<size_t> perm) {
    if (perm) {
        return fmt::format("{}_{:#018x}_{}", stage, hash, *perm);
    }
    return fmt::format("{}_{:#018x}", stage, hash);
}

} // namespace VideoCore
