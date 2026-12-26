// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
// Data roles for actual admitted preparation workers. Non-formal executables
// MUST retain their old Shared gates; an environment variable cannot admit code.
#include "bundled_runtime_admission.h"
#include "gpu_runtime_state.h"
#include <cstdlib>
#include <optional>
#include <string_view>

namespace BbPreparationPaths {
namespace fs=std::filesystem;
inline void Need(bool ok,const char*why){if(!ok)throw std::runtime_error(why);}
struct Roots {
    fs::path data,work,gpu;
    static Roots Formal(const BbGpuState::Environment&env) {
        Roots result;
        result.data=BbGpuState::Directory(env("BB_DATA_DIR"));
        result.work=BbGpuState::Directory((result.data/"arm64-runtime-work").string(),true);
        const auto base=BbGpuState::Directory(env("BB_ARM_GPU_BASE_DIR"));
        result.gpu=BbGpuState::Formal(env,true);
        Need(result.gpu==base/"arm64-native-v1","preparation requires selected native GPU namespace");
        Need(result.work!=result.gpu&&!BbGpuState::Within(result.work,result.gpu)&&!BbGpuState::Within(result.gpu,result.work),"preparation work/cache separation");
        return result;
    }
    void Pso(const fs::path&packet,const fs::path&scratch)const {
        BbGpuState::Directory(packet.parent_path().string());BbGpuState::Directory(scratch.string());
        Need(BbGpuState::Within(packet.parent_path(),work)&&BbGpuState::Within(scratch,work),"preparation packet/scratch outside admitted launcher work");
        Need(scratch!=packet.parent_path()&&fs::is_empty(scratch),"fresh empty preparation scratch required");
    }
    void Module(const fs::path&packet,const fs::path&output)const {
        const auto automatic=BbGpuState::Directory((gpu/"automatic-game-inputs").string());
        BbGpuState::Directory(packet.parent_path().string());BbGpuState::Directory(output.string());
        Need(BbGpuState::Within(packet.parent_path(),automatic)&&BbGpuState::Within(output,automatic),"module packet/output outside selected automatic input tree");
    }
    void Companion(const fs::path&store,const fs::path&game)const {
        BbGpuState::Directory(store.string());
        const auto automatic=gpu/"automatic-game-inputs";
        Need(BbGpuState::Within(store,automatic),"companion store outside selected native input tree");
        if(BbGpuState::Within(game,automatic/"source-views")){
            BbGpuState::Directory(game.string());
            return;
        }
        const auto generation=game.parent_path();
        const auto id=generation.filename().string();
        const std::string_view name{id};
        const auto lower_hex=[](std::string_view value){
            return value.find_first_not_of("0123456789abcdef")==value.npos;
        };
        constexpr std::size_t digest_size=64,nonce_size=32;
        constexpr std::string_view retry_tag="-retry-";
        constexpr std::size_t nonce_offset=digest_size+retry_tag.size();
        const bool digest_prefix=name.size()>=digest_size&&lower_hex(name.substr(0,digest_size));
        const bool retry=name.size()==nonce_offset+nonce_size&&
                         name.substr(digest_size,retry_tag.size())==retry_tag&&
                         lower_hex(name.substr(nonce_offset));
        Need(game.filename()=="view"&&generation.parent_path()==automatic/"catalogue-source-views-v1"&&
             digest_prefix&&(name.size()==digest_size||retry),"companion source outside selected native input roles");
        struct stat info{};
        Need(game==fs::canonical(game)&&!lstat(game.c_str(),&info)&&S_ISDIR(info.st_mode)&&
             info.st_uid==getuid()&&(info.st_mode&0777)==0500,
             "companion catalogue source must be canonical and owner read-only");
    }
};
inline std::optional<Roots> Actual(BbBundledRuntime::Role expected) {
    const auto&code=BbBundledRuntime::Actual();
    if(!code)return std::nullopt;
    Need(code->IsWorker()&&code->role==expected,"preparation executable role mismatch");
    return Roots::Formal([](const char*key){const char*value=getenv(key);return std::string(value?value:"");});
}
}
