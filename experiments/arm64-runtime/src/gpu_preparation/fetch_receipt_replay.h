// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "../fetch_compile_producer.h"

namespace BbFetchCapture {
// GPU preparation only. Decode an ORIGINAL source as owned data, without
// executing its compiler or changing runtime producer/code admission. The
// current worker independently proves the selected current program, full
// target/Profile/ABI and regenerated SPIR-V before publishing any candidate.
Receipt VerifyReplaySourceReceipt(const std::filesystem::path& root,
 const std::filesystem::path& game,const BbFetchStore::Digest& original_compiler);
}
