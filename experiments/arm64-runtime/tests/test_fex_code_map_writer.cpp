// SPDX-License-Identifier: MIT
// Authored metadata only. Exact CodeMapWriter definitions are included by the
// runner; no context, executable code mapping, JIT or guest execution is linked.
#include <algorithm>
#include <atomic>
#include <barrier>
#include <cstring>
#include <fstream>
#include <iostream>
#include <limits>
#include <thread>
#include <vector>
#include <sys/stat.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <FEXCore/Utils/LogManager.h>
#include <FEXCore/Utils/MathUtils.h>
#include <FEXCore/Utils/SpinWaitLock.h>
#include <FEXCore/HLE/SourcecodeResolver.h>
#include <FEXCore/Core/CodeCache.h>
namespace FEXCore::Allocator { void InitializeAllocator(size_t); }

static std::atomic<size_t> Writes{};
static ssize_t ObservedWrite(int fd, const void* bytes, size_t size) {
  ++Writes;
  return ::write(fd, bytes, size);
}
#define write ObservedWrite
#include "writer-definitions.inc"
#undef write

struct Opener final : FEXCore::CodeMapOpener {
  std::string Path;
  bool Disabled{};
  int Calls{};
  explicit Opener(std::string path) : Path(std::move(path)) {}
  int OpenCodeMapFile() override {
    ++Calls;
    if (Disabled) return -1;
    const int fd = open(Path.c_str(), O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0600);
    if (fd < 0) std::abort();
    return fd;
  }
};
static void Require(bool value) { if (!value) std::abort(); }
static constexpr uint64_t Base = 0x100000;
static void Ready(size_t records, int open_calls) {
  std::cout << "{\"status\":\"ready\",\"appended\":" << records
            << ",\"write_calls\":" << Writes.load() << ",\"open_calls\":" << open_calls
            << ",\"game_started\":false,\"guest_compiler_linked\":false}" << std::endl;
}
int main(int argc, char** argv) {
  Require(argc == 3);
  FEXCore::Allocator::InitializeAllocator(getpagesize());
  FEXCore::Allocator::InitializeThread();
  const std::string mode = argv[1], root = argv[2];
  Opener opener(root + "/capture.map");
  FEXCore::ExecutableFileInfo file;
  file.FileId = 0x0101010101010101ULL;
  file.Filename = "/authored/game.elf";
  FEXCore::ExecutableFileSectionInfo section{file, Base, Base, Base + 1024 * 1024};
  if (mode == "disabled") {
    opener.Disabled = true;
    FEXCore::CodeMapWriter writer(opener, true);
    for (size_t i = 0; i < 128; ++i) writer.AppendBlock(section, Base + i);
    Ready(0, opener.Calls);
    return 0;
  }
  if (mode == "filtered") {
    file.Filename = "/run/pressure-vessel/authored.so";
    FEXCore::CodeMapWriter writer(opener);
    for (size_t i = 0; i < 128; ++i) writer.AppendBlock(section, Base + i);
    Ready(0, opener.Calls);
    return 0;
  }
  size_t records = 0;
  {
    FEXCore::CodeMapWriter writer(opener, true);
    writer.AppendSetMainExecutable(file, true);
    if (mode == "single" || mode == "cadence" || mode == "destructor" || mode == "fork") {
      records = mode == "single" ? 1 : mode == "fork" ? 2 : 128;
      for (size_t i = 0; i < records; ++i) writer.AppendBlock(section, Base + i);
      if (mode == "fork") {
        const auto pid = fork(); Require(pid >= 0);
        if (pid == 0) {
          opener.Path = root + "/child.map";
          writer.ResetAfterFork();
          Writes = 0;
          Require(writer.IsWriteEnabled(section));
          writer.AppendSetMainExecutable(file, true);
          for (size_t i = 0; i < 128; ++i) writer.AppendBlock(section, Base + i);
          _exit(0); // Deliberately skip all destructors in the child.
        }
        int status{}; Require(waitpid(pid, &status, 0) == pid && status == 0);
      }
    } else if (mode == "concurrent" || mode == "long-library") {
      // Header + this complete library entry leaves < one block in the
      // buffer, forcing the real overflow path even without contention.
      if (mode == "long-library") file.Filename += std::string(4030, 'x');
      // In the concurrent case, race first library registration as well as
      // overflow reservations and periodic complete-prefix publication.
      constexpr size_t Threads = 8, PerThread = 512;
      std::barrier gate(Threads);
      std::vector<std::thread> workers;
      for (size_t t = 0; t < Threads; ++t) workers.emplace_back([&, t] {
        FEXCore::Allocator::InitializeThread();
        gate.arrive_and_wait();
        for (size_t i = 0; i < PerThread; ++i) writer.AppendBlock(section, Base + t * PerThread + i);
      });
      for (auto& worker : workers) worker.join();
      records = Threads * PerThread;
    } else std::abort();
    if (mode == "single" || mode == "cadence") {
      Ready(records, opener.Calls);
      for (;;) pause(); // Runner sends real SIGTERM; destructor cannot hide loss.
    }
  }
  Ready(records, opener.Calls);
}
