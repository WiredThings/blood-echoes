// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation
import CryptoKit

struct CloudSyncTimeout: Error {}

// Only the waiting thread owns the save lock and commits local changes.
// FileProvider can block indefinitely. Its worker may outlive this call, so it
// only gets cloud paths and private copies, never a writable live save.
private struct CloudDeadline {
    private static let io = DispatchQueue(label: "bbport.icloud", qos: .userInitiated)
    let end: DispatchTime

    func check() throws {
        if DispatchTime.now() >= end { throw CloudSyncTimeout() }
    }

    func wait<T>(_ read: @escaping () throws -> T) throws -> T {
        try check()
        var result: Result<T, Error>?
        let work = DispatchWorkItem {
            result = Result { try check(); return try read() }
        }
        Self.io.async(execute: work)
        guard work.wait(timeout: end) == .success else {
            work.cancel()
            throw CloudSyncTimeout()
        }
        try check()
        guard let result else { throw CloudSyncTimeout() }
        return try result.get()
    }
}

// Lifetime includes any outstanding coordinated copy, even after a timeout.
private final class CloudPayload {
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    var saves: URL { folder.appendingPathComponent("savedata") }

    init(copying source: URL, expected: [String: String]) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        do {
            try fm.copyItem(at: source, to: saves)
            guard try SaveStore.normalInventory(saves).files == expected else {
                throw OnlineError(message: L10n.key("Saves changed. Refresh and try again."))
            }
        } catch {
            try? fm.removeItem(at: folder)
            throw error
        }
    }

    deinit { try? FileManager.default.removeItem(at: folder) }
}

struct CloudSaveVersion: Codable, Identifiable, Sendable {
    let version: Int
    let id: String
    let deviceName: String
    let created: Date
    let clock: [String: Int]
    let files: [String: String]
    let bytes: Int64

    var digest: String { CloudSaves.digest(files) }
    var identity: String { id + "/" + digest }
}

struct CloudSaveChoice: Sendable {
    let device: String
    let digest: String
}

struct CloudSaveResult: Sendable {
    var message: String
    var conflicts: [CloudSaveVersion] = []
    var imported = false
}

enum CloudTransferState: Sendable {
    case local, queued, uploaded, failed(String)
}

private struct CloudSaveState: Codable {
    var device = UUID().uuidString
    var root: String
    var clock: [String: Int] = [:]
    var digest: String?
}

/// Fixed-folder iCloud Drive interoperability without a private CloudKit container.
/// Each installation owns one latest normal-save package. Vector clocks preserve
/// concurrent offline progress; wall-clock timestamps never pick a winner.
struct CloudSaves: Sendable {
    let store: SaveStore
    let root: URL
    var transferStatus: @Sendable (URL) throws -> CloudTransferState = { try CloudSaves.systemTransferStatus($0) }
    private var fm: FileManager { .default }
    private let marker = "Blood Echoes normal save sync v1\n"

    static func automaticRoot(home: URL = FileManager.default.homeDirectoryForCurrentUser) -> URL {
        home.appendingPathComponent("Library/Mobile Documents/com~apple~CloudDocs/Blood Echoes Saves", isDirectory: true)
    }

    static func systemTransferStatus(_ package: URL) throws -> CloudTransferState {
        guard let entries = FileManager.default.enumerator(at: package, includingPropertiesForKeys: nil) else { return .queued }
        var cloudFiles = 0, pending = false
        for case var file as URL in entries {
            file.removeAllCachedResourceValues()
            let value = try file.resourceValues(forKeys: [.isRegularFileKey, .isUbiquitousItemKey, .ubiquitousItemIsUploadedKey, .ubiquitousItemUploadingErrorKey, .ubiquitousItemDownloadingErrorKey])
            guard value.isRegularFile == true else { continue }
            guard value.isUbiquitousItem == true else { pending = true; continue }
            cloudFiles += 1
            if let error = value.ubiquitousItemUploadingError ?? value.ubiquitousItemDownloadingError {
                let ns = error as NSError
                if ns.domain == NSCocoaErrorDomain && ns.code == NSUbiquitousFileUbiquityServerNotAvailable {
                    return .failed(L10n.key("iCloud unavailable (4355). Check your Apple Account and network. Local saves are safe."))
                }
                return .failed(error.localizedDescription)
            }
            if value.ubiquitousItemIsUploaded != true { pending = true }
        }
        return cloudFiles == 0 ? .local : pending ? .queued : .uploaded
    }

    static func digest(_ files: [String: String]) -> String {
        let data = try! JSONSerialization.data(withJSONObject: files, options: [.sortedKeys])
        return SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    static func dominates(_ a: [String: Int], _ b: [String: Int]) -> Bool {
        b.allSatisfy { a[$0.key, default: 0] >= $0.value } && a.contains { $0.value > b[$0.key, default: 0] }
    }

    private func fail(_ message: String) -> OnlineError { OnlineError(message: L10n.key(message)) }

    private func coordinated<T>(_ url: URL, writing: Bool = false, _ body: (URL) throws -> T) throws -> T {
        var error: NSError?
        var result: Result<T, Error>?
        let coordinator = NSFileCoordinator(filePresenter: nil)
        if writing {
            coordinator.coordinate(writingItemAt: url, options: .forReplacing, error: &error) { coordinatedURL in result = Result { try body(coordinatedURL) } }
        } else {
            coordinator.coordinate(readingItemAt: url, options: .withoutChanges, error: &error) { coordinatedURL in result = Result { try body(coordinatedURL) } }
        }
        if let error { throw error }
        guard let result else { throw fail("iCloud Drive is not ready. Try again later.") }
        return try result.get()
    }

    private func ready(_ path: URL) throws {
        let value = try path.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey, .isUbiquitousItemKey, .ubiquitousItemDownloadingStatusKey, .ubiquitousItemHasUnresolvedConflictsKey])
        guard value.isSymbolicLink != true else { throw fail("Save folders must not contain symbolic links.") }
        guard value.ubiquitousItemHasUnresolvedConflicts != true else { throw fail("iCloud Drive has an unresolved file conflict. Both saves were preserved.") }
        if value.isUbiquitousItem == true, value.isDirectory != true, value.ubiquitousItemDownloadingStatus != .current {
            try fm.startDownloadingUbiquitousItem(at: path)
            throw fail("iCloud save is downloading. Try again after it finishes.")
        }
    }

    private func prepareRoot(_ deadline: CloudDeadline) throws {
        let canonical = root.resolvingSymlinksInPath().standardizedFileURL
        for protected in [store.user, store.directory] {
            let path = protected.resolvingSymlinksInPath().standardizedFileURL.path
            guard canonical.path != path, !canonical.path.hasPrefix(path + "/"), !path.hasPrefix(canonical.path + "/") else {
                throw fail("The iCloud save folder overlaps local saves or backups.")
            }
        }
        let parent = root.deletingLastPathComponent()
        guard fm.fileExists(atPath: parent.path) else { throw fail("iCloud Drive is not ready. Try again later.") }
        try ready(parent)
        try deadline.check()
        try coordinated(root, writing: true) { url in
            try deadline.check()
            if fm.fileExists(atPath: url.path) {
                try ready(url)
                let tag = url.appendingPathComponent("format.txt")
                guard fm.fileExists(atPath: tag.path) else { throw fail("The iCloud save folder contains other files. Local saves were preserved.") }
                try ready(tag)
                guard (try tag.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? Int.max) <= 1024,
                      try Data(contentsOf: tag) == Data(marker.utf8) else { throw fail("The iCloud save folder contains other files. Local saves were preserved.") }
            } else {
                try deadline.check()
                try fm.createDirectory(at: url, withIntermediateDirectories: false)
                try Data(marker.utf8).write(to: url.appendingPathComponent("format.txt"), options: .atomic)
            }
        }
    }

    private func package(_ device: String) -> URL { root.appendingPathComponent(device + ".bbechoessave") }

    // The caller coordinates access. Only a previously acknowledged package
    // on this Mac may have numbered siblings separated from the active files.
    private func inspect(_ folder: URL, owner: CloudSaveState? = nil) throws -> (head: CloudSaveVersion, extras: [String]) {
        try ready(folder)
        let manifest = folder.appendingPathComponent("manifest.json")
        try ready(manifest)
        guard (try manifest.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? Int.max) <= 1024 * 1024 else { throw fail("Invalid iCloud save package.") }
        let head = try JSONDecoder().decode(CloudSaveVersion.self, from: Data(contentsOf: manifest))
        guard head.version == 1, UUID(uuidString: head.id) != nil, folder.lastPathComponent == head.id + ".bbechoessave",
              head.deviceName.count <= 256, head.created.timeIntervalSince1970.isFinite,
              head.clock.count <= 64, head.clock[head.id, default: 0] > 0,
              head.clock.allSatisfy({ UUID(uuidString: $0.key) != nil && $0.value > 0 && $0.value < 1_000_000_000 }),
              head.bytes > 0, head.bytes <= 256 * 1024 * 1024, head.files.count <= 10000 else { throw fail("Invalid iCloud save package.") }
        let data = folder.appendingPathComponent("savedata")
        try ready(data)
        let mismatch = fail("iCloud save is incomplete or changed. Local saves were preserved.")
        let declared = Set(head.files.keys.map { "savedata/" + $0 }).union(["manifest.json"])
        var extras = [String]()
        var ignored = Set<String>()
        var scanError: Error?
        guard let entries = fm.enumerator(at: folder, includingPropertiesForKeys: nil, errorHandler: { _, error in
            scanError = error; return false
        }) else { throw mismatch }
        for case let file as URL in entries {
            let kind = try file.resourceValues(forKeys: [.isSymbolicLinkKey, .isDirectoryKey, .isRegularFileKey])
            guard kind.isSymbolicLink != true else { throw fail("Save folders must not contain symbolic links.") }
            let path = file.pathComponents.suffix(entries.level).joined(separator: "/")
            let name = file.lastPathComponent
            if kind.isDirectory == true {
                guard path == "savedata" || path.hasPrefix("savedata/") else { throw mismatch }
                try ready(file)
            } else if name == ".DS_Store" || declared.contains(path) {
                try ready(file)
            } else {
                let plain = name.replacingOccurrences(of: #" ([2-9]|[1-9][0-9]+)([.][^./]+)?$"#, with: "$2", options: .regularExpression)
                guard owner?.device == head.id, kind.isRegularFile == true, plain != name,
                      declared.contains(String(path.dropLast(name.count)) + plain),
                      try file.resourceValues(forKeys: [.ubiquitousItemHasUnresolvedConflictsKey]).ubiquitousItemHasUnresolvedConflicts != true else { throw mismatch }
                if path.hasPrefix("savedata/") {
                    ignored.insert(String(path.dropFirst("savedata/".count)))
                }
                extras.append(path)
            }
        }
        if let scanError { throw scanError }
        if !extras.isEmpty {
            guard owner?.clock == head.clock, owner?.digest == head.digest else { throw mismatch }
        }
        let inventory = try SaveStore.normalInventory(data, excluding: ignored)
        guard inventory.files == head.files, inventory.bytes == head.bytes else { throw mismatch }
        return (head, extras)
    }

    private func read(_ url: URL, owner: CloudSaveState, by deadline: CloudDeadline) throws -> CloudSaveVersion {
        let first = try coordinated(url) { try inspect($0, owner: owner) }
        guard !first.extras.isEmpty else { return first.head }
        // Recheck under the common parent lock. Keep every alternate byte,
        // even if a numbered copy differs or is still a cloud placeholder.
        return try coordinated(root, writing: true) { parent in
            let folder = parent.appendingPathComponent(url.lastPathComponent)
            let checked = try inspect(folder, owner: owner)
            let recovery = parent.appendingPathComponent("Recovered-" + UUID().uuidString)
            for path in checked.extras {
                try deadline.check()
                let target = recovery.appendingPathComponent(path)
                try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
                try deadline.check()
                try fm.moveItem(at: folder.appendingPathComponent(path), to: target)
            }
            return try inspect(folder).head
        }
    }

    private func fetch(_ head: CloudSaveVersion, by deadline: CloudDeadline) throws -> CloudPayload {
        try deadline.wait { [self] in
            try coordinated(package(head.id)) { folder in
                let latest = try inspect(folder).head
                guard latest.files == head.files, latest.clock == head.clock else { throw fail("Saves changed. Refresh and try again.") }
                try deadline.check()
                return try CloudPayload(copying: folder.appendingPathComponent("savedata"), expected: head.files)
            }
        }
    }

    /// Called under store.locked. One budget covers all cloud waits combined.
    func synchronize(choice: CloudSaveChoice? = nil, timeout: TimeInterval = 120) throws -> CloudSaveResult {
        let deadline = CloudDeadline(end: .now() + timeout)
        try store.recoverInterruptedQuickload()
        try deadline.wait { try self.prepareRoot(deadline) }
        let stateURL = store.directory.appendingPathComponent("cloud-state.json")
        var state: CloudSaveState
        if fm.fileExists(atPath: stateURL.path) {
            try deadline.wait { try self.ready(stateURL) }
            guard (try stateURL.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? Int.max) <= 65536 else { throw fail("Invalid iCloud save state.") }
            state = try JSONDecoder().decode(CloudSaveState.self, from: Data(contentsOf: stateURL))
            guard UUID(uuidString: state.device) != nil, state.clock.count <= 64,
                  state.clock.allSatisfy({ UUID(uuidString: $0.key) != nil && $0.value > 0 && $0.value < 1_000_000_000 }) else { throw fail("Invalid iCloud save state.") }
            if state.root != root.standardizedFileURL.path { state = CloudSaveState(root: root.standardizedFileURL.path) }
        } else { state = CloudSaveState(root: root.standardizedFileURL.path) }
        let heads = try deadline.wait { [self, state] in
            let urls = try fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil).filter { $0.pathExtension == "bbechoessave" }
            guard urls.count <= 64 else { throw fail("Too many iCloud save devices. Local saves were preserved.") }
            return try urls.map { try deadline.check(); return try read($0, owner: state, by: deadline) }
        }
        let live = store.user.appendingPathComponent("savedata")
        let local = try store.currentGameSave() == nil ? nil : SaveStore.normalInventory(live)
        var files = local?.files
        let localDigest = files.map(Self.digest)
        let changed = localDigest != state.digest
        var localClock = state.clock
        let ownRevision = max(state.clock[state.device, default: 0], heads.first(where: { $0.id == state.device })?.clock[state.device, default: 0] ?? 0)
        if changed && files != nil { localClock[state.device] = ownRevision + 1 }
        var candidates = heads
        if let local {
            candidates.append(CloudSaveVersion(version: 1, id: state.device, deviceName: L10n.key("This Mac (current saves)"), created: Date(), clock: localClock, files: local.files, bytes: local.bytes))
        }
        try deadline.check()
        let frontier = candidates.filter { item in !candidates.contains { Self.dominates($0.clock, item.clock) } }
        let conflicts = Set(frontier.map(\.digest)).count > 1
        if conflicts && choice == nil {
            // No writes to any save payload or pointer on conflict.
            try fm.createDirectory(at: store.directory, withIntermediateDirectories: true)
            try JSONEncoder().encode(state).write(to: stateURL, options: .atomic)
            let unique = Dictionary(frontier.map { ($0.identity, $0) }, uniquingKeysWith: { _, last in last })
            return CloudSaveResult(message: L10n.key("Different save progress found. Choose which progress to continue."), conflicts: Array(unique.values).sorted { $0.created > $1.created })
        }
        var winner = frontier.first
        if let choice {
            guard let selected = candidates.first(where: { $0.id == choice.device && $0.digest == choice.digest }) else { throw fail("Saves changed. Refresh and try again.") }
            winner = selected
        }
        guard let winner else { return CloudSaveResult(message: L10n.key("No game saves yet.")) }
        if conflicts && choice != nil {
            // Preserve losing remote payloads locally too, including a stale
            // head owned by this device after an interrupted state-file write.
            var copied = Set<String>()
            for head in heads where head.digest != winner.digest && copied.insert(head.digest).inserted {
                let copy = try fetch(head, by: deadline)
                let expected = Dictionary(uniqueKeysWithValues: head.files.map { ("savedata/" + $0.key, $0.value) })
                let existing = try store.backups().first { $0.label == "iCloud conflict backup" && $0.files == expected }
                if let existing { _ = try store.verify(existing) }
                else {
                    try withExtendedLifetime(copy) {
                        _ = try store.backup(label: "iCloud conflict backup", source: copy.folder, kinds: ["savedata"])
                    }
                }
            }
        }
        // Merely observing equal contents does not create a new causal edit.
        // Otherwise two Macs would endlessly acknowledge each other's copies.
        var merged = state.clock
        for head in heads { for (device, revision) in head.clock { merged[device] = max(merged[device, default: 0], revision) } }
        var imported = false
        if winner.digest != localDigest {
            // Re-read under coordination before making the durable local backup.
            let copy = try fetch(winner, by: deadline)
            try deadline.check()
            try withExtendedLifetime(copy) {
                try store.restoreCloudNormal(copy.saves, conflict: conflicts)
            }
            files = winner.files; imported = true
        }
        guard let files else { throw fail("Invalid iCloud save package.") }
        let publish = choice != nil || !heads.contains(where: { $0.files == files })
        if publish {
            merged[state.device] = max(merged[state.device, default: 0], ownRevision) + 1
            guard merged.count <= 64, merged.values.allSatisfy({ $0 < 1_000_000_000 }) else { throw fail("Invalid iCloud save state.") }
            let target = package(state.device)
            try deadline.check()
            let copy = try CloudPayload(copying: live, expected: files)
            guard try SaveStore.normalInventory(live).files == files else { throw fail("Save changed during backup; nothing was replaced.") }
            try deadline.wait { [self, state, merged] in
                try coordinated(target, writing: true) { url in
                    try deadline.check()
                    // Build outside Drive so it only sees the finished package.
                    let stage = copy.folder
                    let inventory = try SaveStore.normalInventory(copy.saves)
                    guard inventory.files == files, inventory.bytes <= 256 * 1024 * 1024, files.count <= 10000 else { throw fail("Save changed during backup; nothing was replaced.") }
                    let record = CloudSaveVersion(version: 1, id: state.device, deviceName: String((Host.current().localizedName ?? "Mac").prefix(256)), created: Date(), clock: merged, files: files, bytes: inventory.bytes)
                    try JSONEncoder().encode(record).write(to: stage.appendingPathComponent("manifest.json"), options: .atomic)
                    let previous = heads.first { $0.id == state.device }
                    if fm.fileExists(atPath: url.path) {
                        let current = try inspect(url).head
                        guard current.clock == previous?.clock, current.files == previous?.files else { throw fail("Saves changed. Refresh and try again.") }
                        try deadline.check()
                        _ = try fm.replaceItemAt(url, withItemAt: stage)
                    } else {
                        guard previous == nil else { throw fail("Saves changed. Refresh and try again.") }
                        try deadline.check()
                        try fm.moveItem(at: stage, to: url)
                    }
                }
            }
        }
        state.clock = merged; state.digest = Self.digest(files)
        try fm.createDirectory(at: store.directory, withIntermediateDirectories: true)
        try JSONEncoder().encode(state).write(to: stateURL, options: .atomic)
        let observedPackage = publish ? package(state.device) : package(heads.first(where: { $0.files == files })?.id ?? winner.id)
        let transfer: CloudTransferState
        do { transfer = try deadline.wait { try self.transferStatus(observedPackage) } }
        catch is CloudSyncTimeout { throw CloudSyncTimeout() }
        catch { transfer = .failed(error.localizedDescription) }
        let message: String
        switch transfer {
        case .failed(let problem): message = L10n.format("iCloud transfer paused: %@", problem)
        case .uploaded: message = L10n.key("macOS confirmed the save files uploaded.")
        case .queued: message = L10n.key("Saved to iCloud Drive. macOS handles uploading.")
        case .local: message = L10n.key("iCloud Drive has not confirmed these files. Local copies are preserved.")
        }
        return CloudSaveResult(message: message, imported: imported)
    }
}
