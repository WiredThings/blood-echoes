// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation
import Darwin

/// Only the original persistent loose-Mod entry. No image, patch, CPU or GPU
/// compilation is started here, and no result authorizes a game/native import.
struct ModPreparationRequest: Equatable, Sendable {
    let repository: URL
    let python: URL
    let arguments: [String]
    let environment: [String: String]
    let configuration: Data?
    let sourceRevisions: [UInt64]

    static func make(repository: URL, environment env: [String: String], configuration: Data?,
                     sourceRevisions: [UInt64]) -> Self? {
        guard env["BB_RENDERER"] == "metal", let python = env["PYTHON"], !python.isEmpty,
              let game = env["BB_GAME_DIR"], !game.isEmpty,
              let data = env["BB_DATA_DIR"], !data.isEmpty,
              let mods = env["BB_MODS_DIR"], let config = env["BB_MODS_CONFIG"] else { return nil }
        let enabled = env["BB_MODS_ENABLED"] ?? "1"
        guard ["0", "1"].contains(enabled) else { return nil }
        guard ["official", "community"].contains(env["BB_CHINESE_SOURCE"] ?? "official") else { return nil }
        let community = env["BB_CHINESE_SOURCE"] == "community"
        if enabled == "0" && !community { return nil }
        var arguments = [repository.appendingPathComponent("native-runtime-tools/image_preparation_products.py").path,
                         "--prepare-mods", game, "--out", URL(fileURLWithPath: data).appendingPathComponent("out").path,
                         "--mods-dir", mods, "--config", config, "--enabled", enabled]
        if community {
            guard let folder = env["BB_CHINESE_TRANSLATION_DIR"], !folder.isEmpty,
                  let language = env["BB_CHINESE_LANGUAGE"], ["10", "11"].contains(language) else { return nil }
            arguments += ["--last-mod", folder]
        }
        // The original entry also falls back when its cache overlaps inputs.
        // Do not turn writes of our own idle report/cache into an edit loop.
        var sources = [game]
        if enabled == "1" { sources += [mods, game + "-mods"] }
        if community { sources.append(env["BB_CHINESE_TRANSLATION_DIR"]!) }
        let outputs = ["out", "arm64-runtime-work", "input-confirmations"].map {
            LaunchInputMonitor.physicalPath(URL(fileURLWithPath: data).appendingPathComponent($0))
        }
        for source in sources {
            let root = LaunchInputMonitor.physicalPath(URL(fileURLWithPath: source))
            if outputs.contains(where: { $0 == root || $0.hasPrefix(root.hasSuffix("/") ? root : root + "/") }) { return nil }
        }
        let keys = ["PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "PYTHONHOME", "BB_DATA_DIR",
                    "BB_CHINESE_SOURCE", "BB_CHINESE_LANGUAGE", "BB_CHINESE_TRANSLATION_DIR"]
        var environment = env.filter { keys.contains($0.key) }
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONNOUSERSITE"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        return Self(repository: repository, python: URL(fileURLWithPath: python), arguments: arguments,
                    environment: environment, configuration: enabled == "1" ? selectionConfiguration(configuration) : nil,
                    sourceRevisions: sourceRevisions)
    }

    /// scripts/mods.py selected() consumes only these two arrays. Formatting or
    /// unrelated metadata must not enqueue the original Mod preparation again.
    /// Invalid input stays byte-bound so the original loader still diagnoses it.
    private static func selectionConfiguration(_ data: Data?) -> Data? {
        let object: [String: Any]
        if let data {
            guard let value = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { return data }
            object = value
        } else { object = [:] }
        guard let order = (object["order"] ?? [String]()) as? [String],
              let disabled = (object["disabled"] ?? [String]()) as? [String] else { return data }
        // Match Python's exact string membership rather than Swift's Unicode
        // canonical-equivalence comparison. Disabled order and duplicates do not
        // affect selected(), while the remaining load order is preserved.
        var disabledNames = Set<Data>()
        let disabledOrder = disabled.filter { disabledNames.insert(Data($0.utf8)).inserted }
            .sorted { $0.utf8.lexicographicallyPrecedes($1.utf8) }
        var orderedNames = Set<Data>()
        let selectedOrder = order.filter {
            let name = Data($0.utf8)
            return !disabledNames.contains(name) && orderedNames.insert(name).inserted
        }
        return (try? JSONSerialization.data(withJSONObject: ["order": selectedOrder, "disabled": disabledOrder],
                                            options: [.sortedKeys])) ?? data
    }

    var reportURL: URL { URL(fileURLWithPath: environment["BB_DATA_DIR"]!).appendingPathComponent("out/mod-preparation.json") }
}

final class ModPreparationControl: @unchecked Sendable {
    private let lock = NSLock()
    private var process: Process?
    private var cancelled = false
    func begin(_ value: Process) -> Bool {
        lock.lock(); defer { lock.unlock() }
        guard !cancelled else { return false }
        do { try value.run(); process = value; return true } catch { return false }
    }
    func finish() { lock.lock(); process = nil; lock.unlock() }
    func cancel() {
        lock.lock(); cancelled = true
        if let process, process.isRunning { kill(process.processIdentifier, SIGINT) }
        lock.unlock()
    }
}

struct ModPreparationResult: Sendable {
    let status: Int32
    let seconds: TimeInterval
    let output: String
    let temporaryViewRemoved: Bool
    var backend: [String: Any] {
        for line in output.split(separator: "\n").reversed() where line.hasPrefix("Mod view preparation: ") {
            let json = line.dropFirst("Mod view preparation: ".count)
            return (try? JSONSerialization.jsonObject(with: Data(json.utf8))) as? [String: Any] ?? [:]
        }
        return [:]
    }

    static func run(_ request: ModPreparationRequest, control: ModPreparationControl) -> Self {
        let start = ProcessInfo.processInfo.systemUptime
        let startedAt = Date().timeIntervalSince1970
        let process = Process(), pipe = Pipe()
        process.executableURL = request.python; process.arguments = request.arguments
        process.currentDirectoryURL = request.repository; process.environment = request.environment
        process.standardInput = FileHandle.nullDevice; process.standardOutput = pipe; process.standardError = pipe
        guard control.begin(process) else { return Self(status: -1, seconds: 0, output: "", temporaryViewRemoved: false) }
        // Keep draining even after the bounded diagnostic tail fills.
        var tail = Data()
        while let part = try? pipe.fileHandleForReading.read(upToCount: 16 * 1024), !part.isEmpty {
            tail.append(part)
            if tail.count > 128 * 1024 { tail.removeFirst(tail.count - 128 * 1024) }
        }
        process.waitUntilExit(); control.finish()
        let output = String(decoding: tail, as: UTF8.self)
        var removed = false
        // The original uncached fallback belongs to a launch EXIT trap. An
        // idle preparation never hands it to a game, so release only that
        // exact owned temporary role, retaining confirmed cached generations.
        if process.terminationStatus == 0, let last = output.split(separator: "\n").last, last.hasPrefix("/") {
            let view = URL(fileURLWithPath: String(last)).standardizedFileURL
            let outIndex = request.arguments.firstIndex(of: "--out")!
            let out = URL(fileURLWithPath: request.arguments[outIndex + 1]).resolvingSymlinksInPath()
            let game = URL(fileURLWithPath: request.arguments[2]).resolvingSymlinksInPath()
            var info = stat()
            if view != game, view.deletingLastPathComponent() == out, view.lastPathComponent.hasPrefix("mod-game-"),
               lstat(view.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR, info.st_uid == getuid(),
               Double(info.st_birthtimespec.tv_sec) + Double(info.st_birthtimespec.tv_nsec) / 1_000_000_000 >= startedAt,
               view.resolvingSymlinksInPath() == view {
                do { try FileManager.default.removeItem(at: view); removed = true } catch { }
            }
        }
        return Self(status: process.terminationStatus, seconds: ProcessInfo.processInfo.systemUptime - start,
                    output: output, temporaryViewRemoved: removed)
    }
}

/// Coalesce edits and serialize the existing entry. A completed older edit
/// cannot confirm a newer request, and Play flushes only the pending debounce.
@MainActor
final class ModPreparation {
    typealias Runner = @Sendable (ModPreparationRequest, ModPreparationControl) async -> ModPreparationResult
    private let runner: Runner
    private let delay: UInt64
    private var desired: ModPreparationRequest?
    private var attempted: ModPreparationRequest?
    private var active: ModPreparationRequest?
    private var timer: Task<Void, Never>?
    private var control: ModPreparationControl?
    private var stopped = false
    private(set) var starts = 0
    private(set) var staleCompletions = 0
    private(set) var lastResult: ModPreparationResult?
    var changed: (() -> Void)?
    var pending: Bool { active != nil || desired != nil && desired != attempted }

    init(delay: UInt64 = 350_000_000, runner: @escaping Runner = { request, control in
        await Task.detached(priority: .utility) { ModPreparationResult.run(request, control: control) }.value
    }) { self.delay = delay; self.runner = runner }

    func update(_ request: ModPreparationRequest?) {
        guard !stopped, desired != request else { return }
        desired = request; timer?.cancel(); timer = nil
        if active == nil { schedule() }
        changed?()
    }
    func flush() { timer?.cancel(); timer = nil; if active == nil { begin() } }
    func stop() { stopped = true; desired = nil; timer?.cancel(); timer = nil; control?.cancel() }
    private func schedule() {
        guard desired != nil, desired != attempted else { return }
        timer = Task { [weak self] in
            guard let self else { return }
            do { try await Task.sleep(nanoseconds: self.delay) } catch { return }
            self.timer = nil; self.begin()
        }
    }
    private func begin() {
        guard !stopped, active == nil, let request = desired, request != attempted else { return }
        active = request; starts += 1
        let control = ModPreparationControl(); self.control = control
        let runner = self.runner
        Task { [weak self] in
            let result = await runner(request, control)
            guard let self, !self.stopped else { return }
            self.active = nil; self.control = nil; self.attempted = request; self.lastResult = result
            if self.desired != request { self.staleCompletions += 1; self.schedule() }
            self.record(request, result: result); self.changed?()
        }
        changed?()
    }
    private func record(_ request: ModPreparationRequest, result: ModPreparationResult) {
        let value: [String: Any] = ["schema": 1, "kind": "original-mod-view-idle-preparation", "starts": starts,
            "stale_completions": staleCompletions, "current_request": desired == request,
            "status": result.status, "seconds": result.seconds, "backend": result.backend,
            "temporary_view_removed": result.temporaryViewRemoved, "native_compilation": false]
        guard let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]) else { return }
        try? FileManager.default.createDirectory(at: request.reportURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: request.reportURL, options: .atomic)
    }
}
