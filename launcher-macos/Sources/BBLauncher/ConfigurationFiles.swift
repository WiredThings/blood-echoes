// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation

/// Small launcher settings, written only when their actual values change.
enum ConfigurationFiles {
    @discardableResult
    static func writeIfChanged(_ data: Data, to url: URL) throws -> Bool {
        if (try? Data(contentsOf: url)) == data { return false }
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: url, options: .atomic)
        return true
    }

    @discardableResult
    static func writeJSON(_ edits: [String: [String]], to url: URL) throws -> Bool {
        let previousData = try? Data(contentsOf: url)
        let previous = previousData.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        var object = previous ?? [:]
        for (key, value) in edits { object[key] = value }
        // Whitespace, dictionary ordering and fields managed by other tools
        // do not constitute a new Mod/patch selection.
        if let previous, NSDictionary(dictionary: previous).isEqual(to: object) { return false }
        var data = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys])
        data.append(0x0A)
        return try writeIfChanged(data, to: url)
    }
}

/// An unsuccessful write remains an edit, rather than becoming disk state on
/// the next filesystem event. A destination change must first commit that edit.
struct PendingJSONConfiguration {
    struct Failure: LocalizedError {
        let url: URL
        let underlying: Error
        var errorDescription: String? { underlying.localizedDescription }
    }

    private struct Draft {
        let edits: [String: [String]]
        let url: URL
    }
    private var draft: Draft?
    var isPending: Bool { draft != nil }

    mutating func save(_ edits: [String: [String]], to url: URL,
                       using write: ([String: [String]], URL) throws -> Bool = ConfigurationFiles.writeJSON) throws {
        if let draft, draft.url != url { try flush(using: write) }
        draft = Draft(edits: edits, url: url)
        try flush(using: write)
    }

    mutating func flush(using write: ([String: [String]], URL) throws -> Bool = ConfigurationFiles.writeJSON) throws {
        guard let draft else { return }
        do {
            _ = try write(draft.edits, draft.url)
            // false means successfully unchanged, not a failed write.
            self.draft = nil
        } catch {
            throw Failure(url: draft.url, underlying: error)
        }
    }
}
