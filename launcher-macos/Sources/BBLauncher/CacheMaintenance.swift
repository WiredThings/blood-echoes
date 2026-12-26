// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation

/// One child for both caches. EOF requests cancellation, including when the
/// launcher goes away. Never transfer the game's login or developer environment.
@MainActor
final class CacheMaintenance {
    private var worker: Process?
    private var control: Pipe?
    private var scheduled: Task<Void, Never>?
    private var ticket: UInt64 = 0
    private(set) var yielding = false

    static func environment(_ source: [String: String], repo: URL) -> [String: String] {
        let allowed: Set<String> = ["BB_GAME_DIR", "BB_MODS_DIR", "BB_MODS_CONFIG", "BB_MODS_ENABLED",
            "BB_DATA_DIR", "BB_CONFIG", "BB_USER_DIR", "BB_CHINESE_SOURCE", "BB_CHINESE_LANGUAGE",
            "BB_CHINESE_TRANSLATION_DIR", "BB_GAME_MENU", "BB_GS_DEBUG"]
        var result = source.filter { key, value in
            allowed.contains(key) || ((key.hasPrefix("BB_MTL_") || key == "BB_LAYER_USE_CACHE")
                && (value == "0" || value == "1") && !key.contains("TOKEN") && !key.contains("SECRET"))
        }
        result["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        result["HOME"] = NSHomeDirectory()
        result["TMPDIR"] = NSTemporaryDirectory()
        result["PYTHONHOME"] = repo.appendingPathComponent("python").path
        result["PYTHONNOUSERSITE"] = "1"
        result["PYTHONDONTWRITEBYTECODE"] = "1"
        return result
    }

    func schedule(_ configuration: @escaping @MainActor () -> (URL, [String: String])?) {
        guard !yielding else { return }
        scheduled?.cancel()
        ticket &+= 1
        let id = ticket
        scheduled = Task { [weak self] in
            // A retry only resumes interrupted work. Never spin on an invalid cache.
            var delay: UInt64 = 2_000_000_000
            while !Task.isCancelled {
                do { try await Task.sleep(nanoseconds: delay) }
                catch { return }
                delay = 30_000_000_000
                guard let self, self.ticket == id, !self.yielding else { return }
                guard let (repo, values) = configuration(), self.worker == nil else { continue }
                let process = Process(), input = Pipe()
                process.currentDirectoryURL = repo
                process.executableURL = repo.appendingPathComponent("python/bin/python3")
                process.arguments = ["-B", "-s", "native-runtime-tools/launcher_local_aot.py", "--idle-maintenance"]
                process.environment = Self.environment(values, repo: repo)
                process.standardInput = input
                process.standardOutput = FileHandle.nullDevice
                process.standardError = FileHandle.nullDevice
                // Darwin can stall background executable page-ins for tens of
                // seconds before the child even starts watching the Play pipe.
                // Use utility I/O. The worker still lowers its CPU priority.
                process.qualityOfService = .utility
                do { try process.run() } catch { return }
                self.worker = process
                self.control = input
                while process.isRunning {
                    do { try await Task.sleep(nanoseconds: 80_000_000) }
                    catch { return }
                }
                guard self.ticket == id else { return }
                self.worker = nil
                self.control = nil
                if process.terminationStatus != 75 { return }
            }
        }
    }

    func stop() {
        ticket &+= 1
        scheduled?.cancel()
        scheduled = nil
        try? control?.fileHandleForWriting.close()
        control = nil
    }

    func yieldForPlay(_ play: @escaping @MainActor () -> Void) {
        guard !yielding else { return }
        stop()
        guard let child = worker, child.isRunning else { worker = nil; play(); return }
        yielding = true
        let id = ticket
        Task { [weak self] in
            while child.isRunning { try? await Task.sleep(nanoseconds: 25_000_000) }
            guard let self, self.ticket == id else { return }
            self.worker = nil
            self.yielding = false
            play()
        }
    }
}
