import XCTest
@testable import BBLauncher

final class PendingJSONConfigurationTests: XCTestCase {
    private var root: URL!

    override func setUpWithError() throws {
        root = URL(fileURLWithPath: "/private/tmp/bb-config-draft-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws { try FileManager.default.removeItem(at: root) }

    func testFailedSaveRetainsActualSelectionAndRetryMergesLatestUnknownFields() throws {
        let url = root.appendingPathComponent("mods.json")
        try Data(#"{"order":["old"],"disabled":[],"other":"before"}"#.utf8).write(to: url)
        let edits = ["order": ["B", "A"], "disabled": ["A"]]
        let oldDisk = try Data(contentsOf: url)
        var save = PendingJSONConfiguration()
        var attempts = 0
        let failure: ([String: [String]], URL) throws -> Bool = { observed, target in
            attempts += 1
            XCTAssertEqual(observed, edits)
            XCTAssertEqual(target, url)
            throw CocoaError(.fileWriteNoPermission)
        }
        XCTAssertThrowsError(try save.save(edits, to: url, using: failure)) { error in
            XCTAssertEqual((error as? PendingJSONConfiguration.Failure)?.url, url)
        }
        XCTAssertTrue(save.isPending)
        XCTAssertEqual(try Data(contentsOf: url), oldDisk)
        XCTAssertThrowsError(try save.flush(using: failure))
        XCTAssertTrue(save.isPending)
        XCTAssertEqual(attempts, 2)

        // Outside edits to fields the launcher does not own are retained, while
        // its pending UI selection wins over the old/external selection.
        try Data(#"{"order":["outside"],"disabled":[],"other":"after"}"#.utf8).write(to: url)
        try save.flush()
        XCTAssertFalse(save.isPending)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        XCTAssertEqual(object["order"] as? [String], edits["order"])
        XCTAssertEqual(object["disabled"] as? [String], edits["disabled"])
        XCTAssertEqual(object["other"] as? String, "after")
    }

    func testNewUiEditReplacesFailedDraftWithoutReloadingDisk() throws {
        let url = root.appendingPathComponent("patches.json")
        var save = PendingJSONConfiguration()
        XCTAssertThrowsError(try save.save(["enabled": ["A"], "disabled": []], to: url) { _, _ in
            throw CocoaError(.fileWriteNoPermission)
        })
        let latest = ["enabled": ["B"], "disabled": ["A"]]
        XCTAssertThrowsError(try save.save(latest, to: url) { _, _ in
            throw CocoaError(.fileWriteNoPermission)
        })
        var observed: [String: [String]]?
        try save.flush { edits, target in
            observed = edits
            XCTAssertEqual(target, url)
            return try ConfigurationFiles.writeJSON(edits, to: target)
        }
        XCTAssertEqual(observed, latest)
        XCTAssertFalse(save.isPending)
    }

    func testDestinationCannotChangeUntilOriginalPendingWriteSucceeds() throws {
        let oldURL = root.appendingPathComponent("old/mods.json")
        let newURL = root.appendingPathComponent("new/mods.json")
        let oldEdits = ["order": ["old-choice"], "disabled": []]
        let newEdits = ["order": ["new-choice"], "disabled": []]
        var save = PendingJSONConfiguration()
        let fail: ([String: [String]], URL) throws -> Bool = { _, target in
            XCTAssertEqual(target, oldURL)
            throw CocoaError(.fileWriteNoPermission)
        }
        XCTAssertThrowsError(try save.save(oldEdits, to: oldURL, using: fail))
        XCTAssertThrowsError(try save.save(newEdits, to: newURL, using: fail))
        XCTAssertTrue(save.isPending)
        XCTAssertFalse(FileManager.default.fileExists(atPath: newURL.path))
        var writes: [URL] = []
        try save.save(newEdits, to: newURL) { edits, target in
            writes.append(target)
            XCTAssertEqual(edits, target == oldURL ? oldEdits : newEdits)
            return try ConfigurationFiles.writeJSON(edits, to: target)
        }
        XCTAssertEqual(writes, [oldURL, newURL])
        XCTAssertFalse(save.isPending)
    }

    func testSuccessfulUnchangedSaveClearsDraftAndOrdinaryFlushDoesNoWork() throws {
        let url = root.appendingPathComponent("mods.json")
        let edits = ["order": ["A"], "disabled": []]
        try ConfigurationFiles.writeJSON(edits, to: url)
        var save = PendingJSONConfiguration()
        var writes = 0
        try save.save(edits, to: url) { edits, target in
            writes += 1
            XCTAssertFalse(try ConfigurationFiles.writeJSON(edits, to: target))
            return false
        }
        XCTAssertFalse(save.isPending)
        for _ in 0..<100 {
            try save.flush { _, _ in
                writes += 1
                XCTFail("Successful saves must not be repeated during warm Play")
                return true
            }
        }
        XCTAssertEqual(writes, 1)
    }

    func testRealFilesystemFailureRetainsDraftForRecovery() throws {
        let blocker = root.appendingPathComponent("not-a-folder")
        try Data([7]).write(to: blocker)
        let url = blocker.appendingPathComponent("mods.json")
        var save = PendingJSONConfiguration()
        XCTAssertThrowsError(try save.save(["order": ["A"], "disabled": []], to: url))
        XCTAssertTrue(save.isPending)
        XCTAssertEqual(try Data(contentsOf: blocker), Data([7]))
        try FileManager.default.removeItem(at: blocker)
        try save.flush()
        XCTAssertFalse(save.isPending)
        XCTAssertTrue(FileManager.default.fileExists(atPath: url.path))
    }
}
