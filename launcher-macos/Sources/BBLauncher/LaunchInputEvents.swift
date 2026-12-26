// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation
import CoreServices
import Darwin

enum LaunchInputDomain: String, CaseIterable, Sendable {
    case engine, game, uiMod, translation, mods, modSelection, patches
}

/// A completion only confirms the exact revision that was checked. An event
/// arriving during an asynchronous check cannot accidentally confirm new data.
struct LaunchInputRevisions {
    private var revisions: [LaunchInputDomain: UInt64] = [:]
    private var confirmed: [LaunchInputDomain: UInt64] = [:]
    private(set) var checks: [LaunchInputDomain: Int] = [:]
    private var started: [LaunchInputDomain: [UInt64: TimeInterval]] = [:]
    private var seconds: [LaunchInputDomain: TimeInterval] = [:]
    private var managedReused: [LaunchInputDomain: Int] = [:]
    private var managedInspected: [LaunchInputDomain: Int] = [:]
    private var managedJournalSeconds: [LaunchInputDomain: TimeInterval] = [:]

    mutating func managed(_ domain: LaunchInputDomain, reused: Bool, journalSeconds: TimeInterval) {
        if reused { managedReused[domain, default: 0] += 1 }
        else { managedInspected[domain, default: 0] += 1 }
        managedJournalSeconds[domain, default: 0] += journalSeconds
    }

    func revision(_ domain: LaunchInputDomain) -> UInt64 { revisions[domain, default: 0] }
    func needsCheck(_ domain: LaunchInputDomain) -> Bool { confirmed[domain] != revision(domain) }
    mutating func changed(_ domains: Set<LaunchInputDomain>) {
        for domain in domains { revisions[domain] = revision(domain) &+ 1 }
    }
    mutating func begin(_ domain: LaunchInputDomain) -> UInt64 {
        let revision = revision(domain)
        checks[domain, default: 0] += 1
        started[domain, default: [:]][revision] = ProcessInfo.processInfo.systemUptime
        return revision
    }
    mutating func finished(_ domain: LaunchInputDomain, revision: UInt64) {
        if let start = started[domain]?.removeValue(forKey: revision) {
            seconds[domain, default: 0] += ProcessInfo.processInfo.systemUptime - start
        }
    }
    @discardableResult mutating func complete(_ domain: LaunchInputDomain, revision: UInt64) -> Bool {
        finished(domain, revision: revision)
        guard self.revision(domain) == revision else { return false }
        confirmed[domain] = revision
        return true
    }

    var report: [String: Any] {
        Dictionary(uniqueKeysWithValues: LaunchInputDomain.allCases.map { domain in
            (domain.rawValue, ["checks": checks[domain, default: 0], "seconds": seconds[domain, default: 0],
                "revision": revision(domain), "confirmed": !needsCheck(domain),
                "managed_reused": managedReused[domain, default: 0], "managed_inspected": managedInspected[domain, default: 0],
                "managed_journal_seconds": managedJournalSeconds[domain, default: 0]] as [String: Any])
        })
    }
}

struct LaunchInputEvent: Sendable {
    let path: String
    let historyLost: Bool
}

/// Recursive OS events, never directory enumeration or content hashing.
/// The callback owns only a retained buffer; it cannot outlive a model pointer.
final class LaunchInputMonitor {
    private final class Buffer: @unchecked Sendable {
        let lock = NSLock()
        var events: [LaunchInputEvent] = []
        let notify: @Sendable () -> Void
        init(notify: @escaping @Sendable () -> Void) { self.notify = notify }
        func append(_ values: [LaunchInputEvent]) {
            lock.lock()
            if events.count + values.count > 4096 {
                events = [LaunchInputEvent(path: "/", historyLost: true)]
            } else { events.append(contentsOf: values) }
            lock.unlock()
            notify()
        }
        func take() -> [LaunchInputEvent] {
            lock.lock(); defer { lock.unlock() }
            let values = events; events.removeAll(keepingCapacity: true); return values
        }
    }

    private var stream: FSEventStreamRef?
    private let queue = DispatchQueue(label: "BloodEchoes.input-events")
    private var buffer: Buffer?
    private var routes: [LaunchInputDomain: [String]] = [:]
    private(set) var isAvailable = false

    static func physicalPath(_ url: URL) -> String {
        // Foundation may rewrite an existing /private/tmp file to /tmp while
        // keeping a missing sibling under /private/tmp. FSEvents reports the
        // physical path; use the same POSIX namespace for existing/missing inputs.
        var existing = url.standardizedFileURL
        var suffix: [String] = []
        while true {
            if let raw = realpath(existing.path, nil) {
                defer { free(raw) }
                return suffix.reversed().reduce(String(cString: raw)) { $0 + "/" + $1 }
            }
            let parent = existing.deletingLastPathComponent()
            if parent == existing { return url.standardizedFileURL.path }
            suffix.append(existing.lastPathComponent); existing = parent
        }
    }

    static func affected(_ events: [LaunchInputEvent], routes: [LaunchInputDomain: [String]]) -> Set<LaunchInputDomain> {
        if events.contains(where: \.historyLost) { return Set(routes.keys) }
        var result = Set<LaunchInputDomain>()
        for event in events {
            for (domain, roots) in routes where roots.contains(where: {
                event.path == $0 || event.path.hasPrefix($0 + "/") || $0.hasPrefix(event.path + "/")
            }) { result.insert(domain) }
        }
        return result
    }

    func start(routes urls: [LaunchInputDomain: [URL]], notify: @escaping @Sendable () -> Void) {
        stop()
        // Capture before stream registration: SinceNow can miss writes while
        // the service is asynchronously registering the watched roots.
        let since = FSEventsGetCurrentEventId()
        routes = urls.mapValues { $0.map(Self.physicalPath) }
        var roots = Set<String>()
        for (domain, values) in urls {
            for url in values {
                var ancestor = url.standardizedFileURL
                while ancestor.path != "/" {
                    let parent = ancestor.deletingLastPathComponent()
                    // Follow the target AND watch the user-selected link's
                    // parent, so retargeting cannot keep the old confirmation.
                    // Root aliases (/tmp, /var) are OS-owned namespace aliases.
                    if parent.path != "/", (try? FileManager.default.destinationOfSymbolicLink(atPath: ancestor.path)) != nil {
                        let physicalParent = Self.physicalPath(parent)
                        roots.insert(physicalParent)
                        routes[domain, default: []].append(physicalParent + "/" + ancestor.lastPathComponent)
                    }
                    ancestor = parent
                }
            }
        }
        for path in routes.values.flatMap({ $0 }) {
            var directory = URL(fileURLWithPath: path)
            var isDirectory: ObjCBool = false
            while !FileManager.default.fileExists(atPath: directory.path, isDirectory: &isDirectory) || !isDirectory.boolValue {
                let parent = directory.deletingLastPathComponent()
                if parent == directory { break }
                directory = parent
            }
            roots.insert(Self.physicalPath(directory))
        }
        guard !roots.isEmpty else { return }
        let buffer = Buffer(notify: notify); self.buffer = buffer
        var context = FSEventStreamContext(version: 0, info: Unmanaged.passUnretained(buffer).toOpaque(),
            retain: { raw in
                guard let raw else { return nil }
                _ = Unmanaged<Buffer>.fromOpaque(raw).retain(); return raw
            }, release: { raw in
                if let raw { Unmanaged<Buffer>.fromOpaque(raw).release() }
            }, copyDescription: nil)
        let flags = FSEventStreamCreateFlags(kFSEventStreamCreateFlagFileEvents | kFSEventStreamCreateFlagNoDefer | kFSEventStreamCreateFlagWatchRoot | kFSEventStreamCreateFlagFullHistory)
        guard let stream = FSEventStreamCreate(nil, { _, info, count, paths, flags, _ in
            guard let info else { return }
            let buffer = Unmanaged<Buffer>.fromOpaque(info).takeUnretainedValue()
            let names = paths.assumingMemoryBound(to: UnsafePointer<CChar>.self)
            let lost = FSEventStreamEventFlags(kFSEventStreamEventFlagMustScanSubDirs | kFSEventStreamEventFlagUserDropped | kFSEventStreamEventFlagKernelDropped | kFSEventStreamEventFlagEventIdsWrapped | kFSEventStreamEventFlagRootChanged)
            let events = (0..<count).map { index in
                LaunchInputEvent(path: String(cString: names[index]), historyLost: flags[index] & lost != 0)
            }
            buffer.append(events)
        }, &context, Array(roots).sorted() as CFArray, since, 0.15, flags) else { return }
        self.stream = stream
        FSEventStreamSetDispatchQueue(stream, queue)
        isAvailable = FSEventStreamStart(stream)
        if !isAvailable { stop() }
    }

    /// Flushes pending *events*, not filesystem contents, before consuming the
    /// confirmed state at Play. Main-thread work uses the buffered batch directly.
    func takeChanges(flush: Bool = false) -> Set<LaunchInputDomain> {
        if flush, let stream, isAvailable { FSEventStreamFlushSync(stream) }
        let events = buffer?.take() ?? []
        return Self.affected(events, routes: routes)
    }

    func stop() {
        if let stream {
            FSEventStreamStop(stream); FSEventStreamInvalidate(stream); FSEventStreamRelease(stream)
        }
        stream = nil; buffer = nil; isAvailable = false
    }
    deinit { stop() }
}
