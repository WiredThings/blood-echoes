// SPDX-FileCopyrightText: Copyright 2025-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "common/types.h"

namespace Serialization {
/* You should increment versions below once corresponding serialization scheme is changed. */
inline constexpr u32 ShaderBinaryVersion = 10u; // ClipPlanes declared only when read
inline constexpr u32 ShaderMetaVersion = 7u; // bbport: ImageResource::needs_native
inline constexpr u32 PipelineKeyVersion = 5u; // bbport: Info layout (ImageResource::needs_native)
} // namespace Serialization
