// SPDX-FileCopyrightText: Copyright 2025-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later

#include <array>
#include <chrono>
#include <cstdio>
#include <cstddef>
#include <unordered_set>
#include "common/elf_info.h"
#include "common/serdes.h"
#include "video_core/pipeline_cache_retire.h"
#include "common/scope_exit.h"
#include "core/emulator_settings.h"
#include "shader_recompiler/frontend/fetch_shader.h"
#include "shader_recompiler/info.h"
#include "shader_recompiler/profile_cache_wire.h"
#include "video_core/cache_storage.h"
#include "video_core/pipeline_cache_core.h"
#include "video_core/pipeline_cache_shader_metadata.h"
#include "video_core/pipeline_cache_wire_versions.h"
#include "static_variant_native.h"
#if defined(__APPLE__)
#include "static_variant_load.h"
#endif
#if defined(BB_DEV_FETCH_CAPTURE) && BB_DEV_FETCH_CAPTURE
#include "fetch_compile_producer.h"
#endif

namespace VideoCore {

namespace {
using PreloadClock = std::chrono::steady_clock;

template <class Work>
decltype(auto) MeasurePreload(PreloadClock::duration& total, Work work) {
    const auto started = PreloadClock::now();
    SCOPE_EXIT { total += PreloadClock::now() - started; };
    return work();
}
} // namespace

bool PipelineCacheCore::LoadComputePipeline(Serialization::Archive& ar, WarmStages& stages) {
    const auto clear_selection = [&] {
        sel.infos.fill(nullptr);
        sel.modules.fill({});
        sel.fetch_shader.reset();
    };
    clear_selection();
    SCOPE_EXIT { clear_selection(); };
    compute_key.Deserialize(ar);

    const auto sdata = NewComputeSerialization();
    sdata->Deserialize(ar);

    if (!LoadWarmStage(compute_key.value, 0, stages)) {
        return false;
    }

    // bbport: built before it is inserted: a pipeline the driver rejects while preloading throws
    // (Serialization::CorruptData) and leaves no empty entry behind.
    ++stages.pipeline_factory_calls;
    auto pipeline = MeasurePreload(stages.pipeline_factory, [&] {
        return CreateComputePipeline(compute_key, *sel.infos[0], sel.modules[0], *sdata, true);
    });
    if (pipeline) {
        ++stages.pipelines_created;
    }
    const auto [it, is_new] = compute_pipelines.try_emplace(compute_key);
    ASSERT(is_new);
    it.value() = std::move(pipeline);

    sel.infos.fill(nullptr);
    sel.modules.fill({});

    return true;
}

bool PipelineCacheCore::LoadGraphicsPipeline(Serialization::Archive& ar, WarmStages& stages) {
    const auto clear_selection = [&] {
        sel.infos.fill(nullptr);
        sel.modules.fill({});
        sel.fetch_shader.reset();
    };
    clear_selection();
    SCOPE_EXIT { clear_selection(); };
    sel.graphics_key.Deserialize(ar);

    const auto sdata = NewGraphicsSerialization();
    sdata->Deserialize(ar);

    for (int stage_idx = 0; stage_idx < MaxShaderStages; ++stage_idx) {
        const auto& hash = sel.graphics_key.stage_hashes[stage_idx];
        if (!hash) {
            continue;
        }

        if (!LoadWarmStage(hash, stage_idx, stages)) {
            return false;
        }
    }

    ++stages.pipeline_factory_calls;
    auto pipeline = MeasurePreload(stages.pipeline_factory, [&] {
        return CreateGraphicsPipeline(sel.graphics_key, sel.infos, sel.runtime_infos,
                                      sel.fetch_shader, sel.modules, *sdata, true);
    });
    if (pipeline) {
        ++stages.pipelines_created;
    }
    const auto [it, is_new] = graphics_pipelines.try_emplace(sel.graphics_key);
    ASSERT(is_new);
    it.value() = std::move(pipeline);

    sel.infos.fill(nullptr);
    sel.modules.fill({});
    sel.fetch_shader.reset();

    return true;
}

bool PipelineCacheCore::LoadWarmStage(u64 hash, size_t stage, WarmStages& stages) {
    // Only references admitted during this preload can bypass another metadata read.
    // A stale cache can name a permutation slot that a different record has since replaced.
    if (const auto found = stages.by_hash.find(hash); found != stages.by_hash.end()) {
        const auto& cached = found->second;
        const auto& slot = cached.program->modules[cached.permutation];
        if (slot.module == cached.module) {
            sel.infos[stage] = &cached.program->info;
            sel.modules[stage] = cached.module;
            sel.fetch_shader = slot.spec.fetch_shader_data;
            ++stages.reuses;
            return true;
        }
        stages.by_hash.erase(found);
    }

    ++stages.meta_reads;
    std::vector<u8> meta;
    const auto name = fmt::format("{:#018x}", hash);
    MeasurePreload(stages.meta_io, [&] {
        Storage::DataBase::Instance().Load(Storage::BlobType::ShaderMeta, name, meta);
    });
    if (meta.empty()) {
        return false;
    }
    Serialization::Archive archive{std::move(meta)};
    const auto loaded = LoadPipelineStage(archive, stage, stages);
    if (!loaded) {
        return false;
    }
    stages.by_hash.emplace(hash, *loaded);
    return true;
}

std::optional<PipelineCacheCore::WarmStage> PipelineCacheCore::LoadPipelineStage(
    Serialization::Archive& ar, size_t stage, WarmStages& stages) {
    auto program = std::make_unique<Program>();
    Shader::StageSpecialization spec{};
    spec.info = &program->info;
    size_t perm_idx{};
    if (!LoadShaderMeta(ar, program->info, sel.fetch_shader, spec, perm_idx)) {
        return std::nullopt;
    }

    // Permutation hash depends on shader variation index. To prevent collisions, we need insert it
    // at the exact position rather than append

    ShaderModuleHandle module{};
#if defined(BB_DEV_FETCH_CAPTURE) && BB_DEV_FETCH_CAPTURE
    BbFetchCapture::BinaryProof captured_binary;
#endif
    // bbport: a module the driver rejects is a damaged entry (WarmUp rebuilds the cache), not a
    // fatal error as when compiling.
    const auto compile = [&] {
        // Read only when this exact specialization needs a backend module. Other
        // pipeline combinations may already own the validated module at perm_idx.
        std::vector<u32> spv{};
        const auto binary_name = fmt::format("{:#018x}_{}", program->info.pgm_hash, perm_idx);
        ++stages.binary_reads;
        MeasurePreload(stages.binary_io, [&] {
            Storage::DataBase::Instance().Load(Storage::BlobType::ShaderBinary, binary_name, spv);
        });
        // bbport: a SPIR-V binary starts with its magic number and a 5-word header; anything else is
        // a damaged file (crash or power loss while it was written) the driver must not see.
        if (spv.size() < 5 || spv[0] != 0x07230203u) {
            if (!spv.empty()) {
                throw Serialization::CorruptData{"damaged SPIR-V in the shader cache"};
            }
            return ShaderModuleHandle{};
        }

        // Preserve the guest program identity on warm-up too: the Metal shader cache and
        // bounded diagnostic reference selection use the same name as runtime compilation.
        const auto name = GetShaderName(program->info.hw_stage, program->info.pgm_hash, perm_idx);
        ++stages.shader_factory_calls;
        const auto created = MeasurePreload(stages.shader_factory, [&] {
            return CreateShaderModule(spv, name, true);
        });
        if (!created) {
            throw Serialization::CorruptData{"cached SPIR-V rejected by the driver"};
        }
        ++stages.shaders_created;
        #if defined(BB_DEV_FETCH_CAPTURE) && BB_DEV_FETCH_CAPTURE
        if(BbFetchCapture::Producer::Enabled()&&!EmulatorSettings.IsPatchShaders())
            captured_binary={BbFetchStore::WordDigest(spv),spv.size(),false};
#endif
        return created;
    };

    auto it_pgm = program_cache.find(program->info.pgm_hash);
    if (it_pgm == program_cache.end()) {
        // Publish only after the first SPIR-V read, validation and backend creation
        // succeed. A missing/corrupt blob or rejected module leaves no null program.
        module = compile();
        if (!module) return std::nullopt;
        it_pgm = program_cache.try_emplace(program->info.pgm_hash, std::move(program)).first;
    } else {
        const auto& it = std::ranges::find(it_pgm.value()->modules, spec, &Program::Module::spec);
        if (it != it_pgm.value()->modules.end()) {
            // A matching permutation is valid only at its original index. A different index means
            // the store holds entries from more than one cache generation, so this pipeline is
            // left to compile at runtime.
            const auto idx = std::distance(it_pgm.value()->modules.begin(), it);
            if (perm_idx != idx) {
                LOG_WARNING(Render_Vulkan,
                            "Cached permutation {} of {}_{:x} conflicts with index {}, skipping "
                            "preload",
                            perm_idx, program->info.hw_stage, program->info.pgm_hash, idx);
                return std::nullopt;
            }
            module = it->module;
#if defined(BB_DEV_FETCH_CAPTURE) && BB_DEV_FETCH_CAPTURE
            captured_binary=it->capture_proof;
#endif
        } else {
            module = compile();
            if (!module) return std::nullopt;
        }
    }
    auto& admitted = *it_pgm.value();
    spec.info = &admitted.info;
    admitted.InsertPermut(module, std::move(spec), perm_idx);
#if defined(BB_DEV_FETCH_CAPTURE) && BB_DEV_FETCH_CAPTURE
    admitted.modules[perm_idx].capture_proof=captured_binary;
#endif

    sel.infos[stage] = &admitted.info;
    sel.modules[stage] = module;

    return WarmStage{&admitted, perm_idx, module};
}

void PipelineCacheCore::WarmUp() {
    using Clock = PreloadClock;
    const auto started = Clock::now();
    const auto milliseconds = [](Clock::duration elapsed) {
        return std::chrono::duration<double, std::milli>(elapsed).count();
    };
    Clock::duration profile_time{}, catalog_time{}, hydration_time{}, extra_time{};
    u32 num_pipelines{}, num_total_pipelines{}, num_damaged{}, malformed_headers{};
    WarmStages stages;
    const char* outcome = "disabled";
    SCOPE_EXIT {
        std::fprintf(stderr,
                     "GPU pipeline warmup: outcome=%s keys=%u objects=%u malformed_headers=%u "
                     "damaged=%u profile_ms=%.3f catalog_io_ms=%.3f hydrate_ms=%.3f total_ms=%.3f "
                     "stage_meta_reads=%zu stage_reuses=%zu binary_reads=%zu "
                     "shader_factory_calls=%zu shaders_created=%zu "
                     "pipeline_factory_calls=%zu pipelines_created=%zu "
                     "stage_meta_io_ms=%.3f binary_io_ms=%.3f shader_factory_ms=%.3f "
                     "pipeline_factory_ms=%.3f extra_ms=%.3f\n",
                     outcome, num_total_pipelines, num_pipelines, malformed_headers, num_damaged,
                     milliseconds(profile_time), milliseconds(catalog_time),
                     milliseconds(hydration_time), milliseconds(Clock::now() - started),
                     stages.meta_reads, stages.reuses, stages.binary_reads,
                     stages.shader_factory_calls, stages.shaders_created,
                     stages.pipeline_factory_calls, stages.pipelines_created,
                     milliseconds(stages.meta_io), milliseconds(stages.binary_io),
                     milliseconds(stages.shader_factory), milliseconds(stages.pipeline_factory),
                     milliseconds(extra_time));
    };
#if defined(__APPLE__)
    // Bind the small lazy store during loading, not on a new scene's first draw.
    BbStaticVariant::Initialize();
#endif
    if (!EmulatorSettings.IsPipelineCacheEnabled()) {
        return;
    }

    const auto profile_started = Clock::now();
    Storage::DataBase::Instance().SetCacheTag(cache_tag);
    Storage::DataBase::Instance().Open();

    // Shader metadata and SPIR-V filenames share permutation indices. After a backend version
    // change, retaining old blobs alongside new ones can associate a valid metadata entry with
    // a different binary at the same index. Migrate the entire cache before loading any modules.
    constexpr std::array<u32, 4> cache_versions{0x42425043u, Serialization::ShaderBinaryVersion,
                                               Serialization::ShaderMetaVersion,
                                               Serialization::PipelineKeyVersion};
    const auto save_profile = [&] {
        Storage::DataBase::Instance().Save(Storage::BlobType::ShaderProfile, "profile",
                                           EncodeShaderProfile(profile));
    };
    // WarmUp runs before live draws. No save can race the generation switch.
    // Never publish a new profile if the uncertain loose files could remain.
    const auto restart_storage = [&] {
        auto& db = Storage::DataBase::Instance();
        if (!EmulatorSettings.IsPipelineCacheArchived()) {
            const auto name = std::string{Common::ElfInfo::Instance().GameSerial()} + "-" + cache_tag;
            if (!RetireLoosePipelines(Common::FS::GetUserPath(Common::FS::PathType::CacheDir), name)) {
                LOG_WARNING(Render, "Pipeline storage could not be isolated; disabled for this session");
                db.Close();
                return;
            }
        }
        db.FinishPreload();
        save_profile();
    };
    // Check both compiler/cache versions and the device profile.
    std::vector<u8> profile_data{};
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderProfile, "profile", profile_data);
    if (profile_data.empty()) {
        outcome = "missing-profile";
        profile_time = Clock::now() - profile_started;
        // A missing profile also means any remaining blobs have unknown compatibility.
        restart_storage();
        return;
    }
    // The old 80-byte Profile had no invariant bool: byte74 was unspecified
    // padding. Only an explicit feature envelope can declare the new member.
    // Decode legacy named fields without interpreting that padding as true.
    bool versions_match = false;
    Shader::Profile cached_profile{};
    try {
        cached_profile = Shader::ProfileCacheWire::Decode(profile_data, cache_versions).profile;
        versions_match = true;
    } catch (const std::exception& e) {
        LOG_WARNING(Render, "Pipeline cache Profile rejected ({})", e.what());
    }
    profile_time = Clock::now() - profile_started;
    if (!versions_match || cached_profile != profile) {
        outcome = "incompatible-profile";
        // bbport: upstream closed the cache for the session here, so it was never rewritten
        // and every later session compiled every shader again (stutters on each new area).
        // Start a fresh cache for this build and GPU instead.
        LOG_WARNING(Render, "Pipeline cache isn't compatible with current compiler/system: rebuilding it");
        restart_storage();
        return;
    }
    // A compatible legacy profile needs no in-place rewrite or cache clear.

    const auto catalog_started = Clock::now();
    Storage::DataBase::Instance().ForEachBlob(
        Storage::BlobType::PipelineKey, [&](std::vector<u8>&& data) {
            ++num_total_pipelines;
            const auto hydrate_started = Clock::now();
            SCOPE_EXIT { hydration_time += Clock::now() - hydrate_started; };
            // These bytes precede all shared shader/program state. A bad header
            // only disqualifies its own key; live draws may rebuild it normally.
            if (data.size() < 2 * sizeof(u32)) {
                ++malformed_headers;
                return;
            }
            // bbport: a damaged entry (cut short by a crash or a power loss, or rejected by the
            // driver) used to stop the game at every start until the cache was deleted by hand
            // (issues #28, #38, #39). It is counted here and the cache is rebuilt below.
            try {
                Serialization::Archive ar{std::move(data)};
                Serialization::Reader pldata{ar};

                u32 version{};
                pldata.Read(version);
                if (version != Serialization::PipelineKeyVersion) {
                    return;
                }

                u32 is_compute{};
                pldata.Read(is_compute);
                if (is_compute > 1) {
                    ++malformed_headers;
                    return;
                }

                bool result{};
                if (is_compute) {
                    result = LoadComputePipeline(ar, stages);
                } else {
                    result = LoadGraphicsPipeline(ar, stages);
                }

                if (result) {
                    ++num_pipelines;
                }
            } catch (const std::exception& e) {
                if (num_damaged++ == 0) {
                    LOG_WARNING(Render, "Pipeline cache: damaged entry ({})", e.what());
                }
                sel.infos.fill(nullptr);
                sel.modules.fill({});
                sel.fetch_shader.reset();
            }
        });
    catalog_time = Clock::now() - catalog_started - hydration_time;

    if (num_damaged) {
        outcome = "dependent-data-recovery";
        // Nothing preloaded is trusted: modules of a damaged entry may sit in programs that later
        // lookups would reuse. Start as with no cache and write a fresh one.
        LOG_WARNING(Render, "Pipeline cache: {} damaged entries, rebuilding it", num_damaged);
        graphics_pipelines.clear();
        compute_pipelines.clear();
        std::unordered_set<u64> modules;
        for (const auto& [_, program] : program_cache) {
            if (!program) {
                continue;
            }
            for (const auto& permutation : program->modules) {
                if (permutation.module) {
                    modules.insert(permutation.module.value);
                }
            }
        }
        for (const u64 module : modules) {
            DestroyShaderModule(ShaderModuleHandle{module});
        }
        program_cache.clear();
        restart_storage();
        return;
    }

    outcome = "ready";
    if (malformed_headers) {
        LOG_WARNING(Render, "Skipped {} malformed pipeline key headers", malformed_headers);
    }
    LOG_INFO(Render, "Preloaded {} pipelines", num_pipelines);
    if (num_total_pipelines > num_pipelines) {
        LOG_WARNING(Render, "{} stale pipelines were found. Consider re-generating the cache",
                    num_total_pipelines - num_pipelines);
    }

    MeasurePreload(extra_time, [&] { WarmExtraPipelines(); });
    Storage::DataBase::Instance().FinishPreload();
}

void PipelineCacheCore::Sync() {
    Storage::DataBase::Instance().Close();
}

} // namespace VideoCore
