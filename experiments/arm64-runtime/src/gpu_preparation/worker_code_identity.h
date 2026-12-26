// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <array>
#include <filesystem>
#include <optional>

namespace BbBundledRuntime {
using WorkerCodeDigest=std::array<unsigned char,32>;
inline constexpr char StaticModuleLinkage[]="static-compiler-objects-v1";
inline constexpr char StaticPsoLinkage[]="static-normal-psoworker-v1";
// The exact renderer capture-provenance role of an admitted static module
// worker. It is never a load-graph member. No renderer bytes are read here.
__attribute__((visibility("default"))) std::optional<std::filesystem::path>
AdmittedStaticModuleRenderer();
// Process-local observation from actual worker admission only. Legacy workers
// prove the loaded renderer. Static module workers independently prove their
// actual executable/loaded images and the capture renderer's declared bytes.
// Formal mismatch throws; raw legacy QA/non-worker callers retain HashFile.
__attribute__((visibility("default"))) std::optional<WorkerCodeDigest>
AdmittedWorkerLibrarySHA256(const std::filesystem::path& actual_backend);
}
