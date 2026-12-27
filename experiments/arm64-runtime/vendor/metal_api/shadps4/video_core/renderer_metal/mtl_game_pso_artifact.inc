// SPDX-License-Identifier: GPL-2.0-or-later
// Included by the original PsoCache TU, after CreateWithArchive. Both game and
// helper producers use its one artifact implementation and publication policy.
namespace GamePso {
struct Attempt {
    id state = nil;
    bool handled{};
    bool archive_hit{};
    std::string prepared_key;
};

Attempt TryArtifact(PsoCache& cache, void* descriptor, bool compute,
                    const CompiledShader& primary, const CompiledShader* fragment,
                    std::string& error) {
    Attempt result;
    const bool prepare = cache.ArtifactPreparation();
    // Preparation may not silently fall through to an untracked source PSO.
    result.handled = prepare;
    try {
    if (!primary.persistent_identity.valid() ||
        (fragment && !fragment->persistent_identity.valid())) {
        if (prepare) error = "current successful function identity unavailable";
        return result;
    }
    const auto descriptor_id = PsoCache::ArtifactDescriptorIdentity(descriptor, compute);
    const auto primary_id = primary.persistent_identity.hex();
    const auto fragment_id = fragment ? fragment->persistent_identity.hex() : std::string{};
    const std::array<std::string_view, 2> functions{primary_id, fragment_id};
    const auto recipe = CanonicalRecipe(compute, descriptor_id,
        std::span<const std::string_view>(functions).first(compute ? 1 : 2));
    if (recipe.empty()) {
        if (prepare) error = "current complete pipeline descriptor identity unavailable";
        return result;
    }
    const auto key = LocalAot::Sha(recipe.data(), recipe.size());
    // Only the aggregate is namespaced by the vertex workaround. The game
    // producer publishes immutable recipes beside that directory. Avoid a
    // redundant file probe for every hit in the resident aggregate.
    if (!prepare && cache.ArchivePath().parent_path().filename() == "vertex-invariant-v1") {
        result.prepared_key = key;
        return result;
    }
    HostPso::ArtifactOutcome outcome;
    auto raw = cache.CreateArtifactPipeline(descriptor, compute, key, prepare, outcome,
        error, prepare && cache.ArtifactCompilationAllowed());
    id state = (__bridge_transfer id)raw;
    if (prepare) {
        // Only digests/enums, no inherited environment, game bytes or account data.
        std::printf("Metal game PSO artifact event: {\"key\":\"%s\",\"descriptor\":\"%s\","
                    "\"primary\":\"%s\",\"fragment\":\"%s\",\"compute\":%s,"
                    "\"primary_route\":%u,\"fragment_route\":%u,\"state\":%u,"
                    "\"archive_sha256\":\"%s\"}\n",
                    key.c_str(), descriptor_id.c_str(), primary_id.c_str(), fragment_id.c_str(),
                    compute ? "true" : "false", unsigned(primary.persistent_identity.route),
                    fragment ? unsigned(fragment->persistent_identity.route) : 0u,
                    unsigned(outcome.state), outcome.archive_sha256.c_str());
    }
    if (outcome.state == HostPso::ArtifactState::Critical) {
        // The existing non-restart protection status; never bypass with source
        // fallback or report a partially prepared recipe as successful.
        std::_Exit(BB_ARM_EXIT_HOST_PROTECTION);
    }
    if (state && outcome.ready()) {
        result.state = state;
        result.handled = true;
        result.archive_hit = outcome.state == HostPso::ArtifactState::Hit;
    } else if (!prepare) {
        // Missing/stale artifacts are optional. The original factory below owns
        // runtime compilation and its main archive, including all failure rules.
        error.clear();
    }
    } catch (...) {
        if (!prepare) error.clear();
        else std::fputs("Metal game PSO candidate preparation failed\n", stderr);
    }
    return result;
}
// Prefer the resident aggregate. A strictly verified secondary hit is clean:
// keep the descriptor for a future full rebuild, but never trigger one here.
template<class Archive, class Descriptor, class Create, class Add>
id CreateRuntime(PsoCache& cache, const Attempt& attempt, Archive& impl, bool loaded,
                 Descriptor* descriptor, Create create, Add add, bool& hit, std::string& error) {
    const auto probe = [&]() -> id {
        if (attempt.prepared_key.empty()) return nil;
        try {
            HostPso::ArtifactOutcome outcome{};
            std::string local_error;
            descriptor.binaryArchives = @[];
            const auto root = cache.ArchivePath().parent_path().parent_path();
            id state = PsoArtifactCreate(impl.mtl_device, descriptor, root,
                cache.PreparationIdentity(), attempt.prepared_key, false, false, false,
                outcome, local_error, create, add);
            if (state && outcome.state == HostPso::ArtifactState::Hit) {
                std::printf("Metal game PSO prepared hit: key=%s aggregate_live=%u\n",
                            attempt.prepared_key.c_str(), unsigned(impl.archive != nil));
                return state;
            }
        } catch (...) {
            // Corrupt or unavailable optional cache. Use the original factory.
        }
        return nil;
    };
    return CreateWithArchive(impl, loaded, descriptor, create, add, hit, error, true, nullptr, probe);
}
} // namespace GamePso
