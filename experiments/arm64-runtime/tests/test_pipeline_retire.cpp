// Native, isolated controls for the actual loose generation exchange.
#include "video_core/pipeline_cache_retire.h"
#include <cassert>
#include <fstream>
#include <unistd.h>

int main() {
    namespace fs = std::filesystem;
    char pattern[] = "/private/tmp/bb-retire-XXXXXX";
    const auto* tmp = mkdtemp(pattern);
    assert(tmp);
    const fs::path gpu{tmp}, root = gpu / "cache";
    const std::string name = "CUSA03173-metal-pt2-img2d-v2-arm64-srt1";
    fs::create_directories(root / name);
    assert(VideoCore::RetireLoosePipelines(root, name));
    std::ofstream(root / name / "profile.bin") << "old";
    std::ofstream(root / name / "other.key") << "keep";
    std::ofstream(root / "unrelated") << "untouched";
    assert(!VideoCore::RetireLoosePipelines(root, "../cache"));
    assert(VideoCore::RetireLoosePipelines(root, name));
    assert(fs::is_empty(root / name));
    assert(fs::file_size(root / "unrelated") == 9);
    int retired = 0;
    for (auto& path : fs::directory_iterator(gpu)) {
        if (path.path() == root) continue;
        ++retired;
        assert(fs::file_size(path.path() / "profile.bin") == 3);
        assert(fs::file_size(path.path() / "other.key") == 4);
    }
    assert(retired == 1);
    fs::create_directory_symlink(root / name, root / (name + "-link"));
    assert(!VideoCore::RetireLoosePipelines(root, name + "-link"));
    fs::remove_all(gpu);
}
