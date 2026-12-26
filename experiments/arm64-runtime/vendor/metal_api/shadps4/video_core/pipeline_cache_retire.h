// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <filesystem>
#include <string>
#ifdef __APPLE__
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace VideoCore {
// Called before any save is queued. Metadata and binaries share permutation
// indices. Never publish a fresh profile over uncertain old dependencies.
// Atomically exchange this backend's loose directory with a fresh empty one.
// The old generation remains intact outside the active cache inventory.
inline bool RetireLoosePipelines(const std::filesystem::path& root, const std::string& name) {
#ifdef __APPLE__
    namespace fs = std::filesystem;
    std::error_code ec;
    if (root.filename() != "cache" || fs::canonical(root, ec) != root || ec ||
        !name.starts_with("CUSA03173-metal") || name.find('/') != std::string::npos ||
        name.find('\0') != std::string::npos) {
        return false;
    }
    const auto active = root / name;
    for (const auto& dir : {root.parent_path(), root, active}) {
        struct stat st {};
        if (lstat(dir.c_str(), &st) || !S_ISDIR(st.st_mode) || st.st_uid != getuid() ||
            (st.st_mode & (S_IWGRP | S_IWOTH))) {
            return false;
        }
    }
    if (fs::is_empty(active, ec) && !ec) {
        return true;
    }
    if (ec) return false;
    auto retired = (root.parent_path() / (".retired-" + name + "-XXXXXX")).string();
    if (!mkdtemp(retired.data())) return false;
    if (renamex_np(active.c_str(), retired.c_str(), RENAME_SWAP | RENAME_NOFOLLOW_ANY) == 0) {
        return true;
    }
    // Failed exchange: only remove our empty temporary directory.
    rmdir(retired.c_str());
#endif
    return false;
}
} // namespace VideoCore
