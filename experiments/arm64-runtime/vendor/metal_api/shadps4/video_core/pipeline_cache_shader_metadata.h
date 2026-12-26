// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <cstddef>
#include <optional>

namespace Serialization {
struct Archive;
}

namespace Shader {
struct Info;
struct StageSpecialization;
namespace Gcn {
struct FetchShaderData;
}
}

namespace VideoCore {
bool LoadShaderMeta(Serialization::Archive& ar, Shader::Info& info,
                    std::optional<Shader::Gcn::FetchShaderData>& fetch_shader_data,
                    Shader::StageSpecialization& spec, size_t& perm_idx);
}
