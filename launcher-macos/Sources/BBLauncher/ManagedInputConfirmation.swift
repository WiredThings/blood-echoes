// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation
import CryptoKit
import Darwin

/// Confirmation of managed assets, never native cache or executable authority.
/// A continuous OS journal proves unchanged contents across launcher processes.
/// A miss invokes the ORIGINAL inspector; there is no metadata-only shortcut.
struct ManagedInputConfirmation {
    let directory: URL
    let python: String
    let journalTool: URL

    struct Result<Value> {
        let value: Value
        let reused: Bool
        let inspectionSeconds: TimeInterval
        let journalSeconds: TimeInterval
    }
    private struct Body<Value: Codable>: Codable {
        var schema = 1
        let binding: [String: String]
        let roots: [String]
        let journal: Data
        let value: Value
    }
    private struct Envelope<Value: Codable>: Codable {
        let body: Body<Value>
        let sha256: String
    }
    static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
    private func encode<Value: Encodable>(_ value: Value) throws -> Data {
        let encoder = JSONEncoder(); encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(value)
    }
    func receiptURL(name: String, binding: [String: String]) throws -> URL {
        directory.appendingPathComponent(name + "-" + Self.digest(try encode(binding)) + ".json")
    }
    private func safeReceipt(_ path: URL) -> Bool {
        var info = stat()
        return lstat(path.path, &info) == 0 && info.st_mode & S_IFMT == S_IFREG
            && info.st_uid == getuid() && info.st_nlink == 1 && info.st_mode & 0o777 == 0o600
            && info.st_size > 0 && info.st_size <= 2 * 1024 * 1024
    }
    private func safeDirectory() -> Bool {
        var info = stat()
        return lstat(directory.path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR
            && info.st_uid == getuid() && info.st_mode & 0o077 == 0
            && LaunchInputMonitor.physicalPath(directory) == directory.path
    }

    private func query(_ roots: [String], previous: Data?) -> Data? {
        guard FileManager.default.isExecutableFile(atPath: python),
              FileManager.default.fileExists(atPath: journalTool.path),
              let request = try? JSONSerialization.data(withJSONObject: ["roots": roots,
                "previous": previous.flatMap { try? JSONSerialization.jsonObject(with: $0) } ?? NSNull()]) else { return nil }
        let process = Process(); process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-B", journalTool.path, "--native-query"]
        var env = ProcessInfo.processInfo.environment
        for key in Array(env.keys) where key.hasPrefix("BB_") || key.hasPrefix("DYLD_") || ["PYTHONPATH", "PYTHONHOME"].contains(key) { env.removeValue(forKey: key) }
        env["PYTHONNOUSERSITE"] = "1"; process.environment = env
        let input = Pipe(), output = Pipe()
        process.standardInput = input; process.standardOutput = output; process.standardError = FileHandle.nullDevice
        do { try process.run() } catch { return nil }
        // The native journal has its own bounded queries; also bound the child
        // as a whole, including an unavailable external volume or service.
        let timeout = DispatchWorkItem {
            if process.isRunning { kill(process.processIdentifier, SIGKILL) }
        }
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 5, execute: timeout)
        defer { timeout.cancel() }
        do { try input.fileHandleForWriting.write(contentsOf: request) } catch {
            try? input.fileHandleForWriting.close(); process.waitUntilExit(); return nil
        }
        try? input.fileHandleForWriting.close()
        let result = output.fileHandleForReading.readDataToEndOfFile(); process.waitUntilExit()
        guard process.terminationStatus == 0, result.count <= 1024 * 1024,
              let token = (try? JSONSerialization.jsonObject(with: result)) as? [String: Any],
              let schema = token["schema"] as? Int, [1, 2].contains(schema), token["complete"] as? Bool == true,
              token["code_roots"] as? Bool == false else { return nil }
        return result
    }

    func inspect<Value: Codable>(name: String, binding: [String: String]?, roots urls: [URL],
                                 allowReuse: Bool, inspector: () throws -> Value) throws -> Result<Value> {
        precondition(!name.isEmpty && name.utf8.count <= 64 && name.utf8.allSatisfy {
            (97...122).contains($0) || (48...57).contains($0) || $0 == 45
        })
        guard let binding else {
            let start = ProcessInfo.processInfo.systemUptime
            let value = try inspector()
            return Result(value: value, reused: false, inspectionSeconds: ProcessInfo.processInfo.systemUptime - start, journalSeconds: 0)
        }
        let roots = Array(Set(urls.map(LaunchInputMonitor.physicalPath))).sorted()
        let path = try receiptURL(name: name, binding: binding)
        var journalSeconds: TimeInterval = 0
        func history(_ previous: Data?) -> Data? {
            let start = ProcessInfo.processInfo.systemUptime
            defer { journalSeconds += ProcessInfo.processInfo.systemUptime - start }
            guard !roots.isEmpty, roots.count <= 16 else { return nil }
            return query(roots, previous: previous)
        }
        if allowReuse, safeDirectory(), safeReceipt(path),
           let data = try? Data(contentsOf: path), data.count <= 2 * 1024 * 1024,
           let saved = try? JSONDecoder().decode(Envelope<Value>.self, from: data),
           saved.body.schema == 1, saved.body.binding == binding, saved.body.roots == roots,
           let body = try? encode(saved.body), Self.digest(body) == saved.sha256,
           let current = history(saved.body.journal),
           let token = (try? JSONSerialization.jsonObject(with: current)) as? [String: Any],
           token["unchanged"] as? Bool == true {
            return Result(value: saved.body.value, reused: true, inspectionSeconds: 0, journalSeconds: journalSeconds)
        }
        let anchor = history(nil)
        let start = ProcessInfo.processInfo.systemUptime
        let value = try inspector()
        let seconds = ProcessInfo.processInfo.systemUptime - start
        if let anchor, let current = history(anchor),
           let token = (try? JSONSerialization.jsonObject(with: current)) as? [String: Any], token["unchanged"] as? Bool == true {
            let body = Body(binding: binding, roots: roots, journal: current, value: value)
            if let data = try? encode(body), let document = try? encode(Envelope(body: body, sha256: Self.digest(data))) {
                try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                if safeDirectory(), !FileManager.default.fileExists(atPath: path.path) || safeReceipt(path) {
                    try? document.write(to: path, options: .atomic)
                    try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path.path)
                }
            }
        }
        return Result(value: value, reused: false, inspectionSeconds: seconds, journalSeconds: journalSeconds)
    }
}
