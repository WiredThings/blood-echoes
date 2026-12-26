import XCTest
@testable import BBLauncher

final class ManagedInputConfirmationTests: XCTestCase {
    struct Report: Codable, Equatable { let identity: String }
    var root: URL!, assets: URL!, source: URL!, store: URL!, tool: URL!
    var python = ""
    let binding = ["helper": "authored-verifier-v1", "selection": "unchanged"]

    override func setUpWithError() throws {
        root = URL(fileURLWithPath: "/private/tmp/bb-managed-confirmation-\(UUID().uuidString)")
        assets = root.appendingPathComponent("assets"); source = assets.appendingPathComponent("file")
        store = root.appendingPathComponent("confirmations")
        try FileManager.default.createDirectory(at: assets, withIntermediateDirectories: true)
        try Data("original".utf8).write(to: source)
        let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        tool = repo.appendingPathComponent("experiments/arm64-runtime/tools/startup_change_journal.py")
        python = try XCTUnwrap(findPython())
    }
    override func tearDownWithError() throws { try FileManager.default.removeItem(at: root) }
    func confirmation(tool override: URL? = nil) -> ManagedInputConfirmation {
        ManagedInputConfirmation(directory: store, python: python, journalTool: override ?? tool)
    }
    func inspect(_ inspector: () throws -> Report) throws -> ManagedInputConfirmation.Result<Report> {
        try confirmation().inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: true, inspector: inspector)
    }
    func report() throws -> Report {
        Report(identity: ManagedInputConfirmation.digest(try Data(contentsOf: source)))
    }
    func receipt() throws -> URL { try confirmation().receiptURL(name: "authored-test", binding: binding) }

    func testFreshInstanceReusesContinuousJournalWithoutInspectorOrAssetRead() throws {
        let first = try inspect { try report() }; XCTAssertFalse(first.reused)
        XCTAssertTrue(FileManager.default.fileExists(atPath: try receipt().path))
        let next = try confirmation().inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: true) {
            XCTFail("unchanged assets were re-inspected"); return Report(identity: "must-not-run")
        }
        XCTAssertTrue(next.reused); XCTAssertEqual(first.value, next.value); XCTAssertEqual(next.inspectionSeconds, 0)
    }
    func testOpaqueVersionTwoHistoryReusesAndStillDetectsActualChanges() throws {
        let bridge = root.appendingPathComponent("compact-journal-bridge.py")
        // The real native query decides continuity. Only the tiny result's
        // lossless encoding is forced, so this does not invent an unchanged flag.
        let script = """
        import base64, hashlib, importlib.util, json, sys, zlib
        spec=importlib.util.spec_from_file_location('actual_journal',\(String(reflecting: tool.path)))
        j=importlib.util.module_from_spec(spec);spec.loader.exec_module(j)
        request=json.load(sys.stdin);value=j._native(request['roots'],request.get('previous'))
        rows=j.event_rows(value);raw=json.dumps(rows,separators=(',',':')).encode()
        value.update(schema=2,events=dict(encoding='zlib-json-rows-v1',count=len(rows),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),data=base64.b64encode(zlib.compress(raw)).decode()))
        print(json.dumps(value,separators=(',',':')))
        """
        try script.write(to: bridge, atomically: true, encoding: .utf8)
        let first = try confirmation(tool: bridge).inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: true) { try report() }
        XCTAssertFalse(first.reused)
        let restored = try confirmation(tool: bridge).inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: true) {
            XCTFail("version two history re-inspected unchanged assets"); return Report(identity: "bad")
        }
        XCTAssertTrue(restored.reused); XCTAssertEqual(restored.value, first.value)
        try Data("modified".utf8).write(to: source)
        let changed = try confirmation(tool: bridge).inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: true) { try report() }
        XCTAssertFalse(changed.reused); XCTAssertNotEqual(changed.value, first.value)
    }
    func testWriteWithRestoredTimestampStillRunsOriginalInspector() throws {
        let first = try inspect { try report() }
        let date = try XCTUnwrap(FileManager.default.attributesOfItem(atPath: source.path)[.modificationDate])
        try Data("modified".utf8).write(to: source)
        try FileManager.default.setAttributes([.modificationDate: date], ofItemAtPath: source.path)
        var calls = 0
        let changed = try inspect { calls += 1; return try report() }
        XCTAssertFalse(changed.reused); XCTAssertEqual(calls, 1); XCTAssertNotEqual(first.value, changed.value)
    }
    func testChangedVerifierCorruptionAndExplicitCheckUseOriginalInspector() throws {
        _ = try inspect { try report() }
        var calls = 0
        let changed = try confirmation().inspect(name: "authored-test", binding: ["helper": "new-v2"], roots: [assets], allowReuse: true) {
            calls += 1; return try report()
        }
        XCTAssertFalse(changed.reused)
        try Data("damaged".utf8).write(to: receipt())
        let repaired = try inspect { calls += 1; return try report() }
        XCTAssertFalse(repaired.reused)
        let forced = try confirmation().inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: false) {
            calls += 1; return try report()
        }
        XCTAssertFalse(forced.reused); XCTAssertEqual(calls, 3)
    }
    func testChangeDuringInspectionCannotPublishConfirmation() throws {
        let result = try inspect {
            let before = try report()
            try Data("changed during inspection".utf8).write(to: source)
            return before
        }
        XCTAssertFalse(result.reused)
        XCTAssertFalse(FileManager.default.fileExists(atPath: try receipt().path))
        let current = try inspect { try report() }; XCTAssertNotEqual(result.value, current.value)
    }
    func testUnavailableJournalRetainsInspectorWithoutPublishingTrust() throws {
        var calls = 0
        let missing = confirmation(tool: root.appendingPathComponent("missing-journal.py"))
        for _ in 0..<2 {
            let result = try missing.inspect(name: "authored-test", binding: binding, roots: [assets], allowReuse: true) {
                calls += 1; return try report()
            }
            XCTAssertFalse(result.reused)
        }
        XCTAssertEqual(calls, 2); XCTAssertFalse(FileManager.default.fileExists(atPath: store.path))
    }
    func testLinkedReceiptIsNotReadOrUsedAsWriteDestination() throws {
        _ = try inspect { try report() }
        let path = try receipt(), other = root.appendingPathComponent("other")
        try Data("retain this".utf8).write(to: other)
        try FileManager.default.removeItem(at: path)
        try FileManager.default.createSymbolicLink(at: path, withDestinationURL: other)
        var called = false
        let result = try inspect { called = true; return try report() }
        XCTAssertTrue(called); XCTAssertFalse(result.reused)
        XCTAssertEqual(try String(contentsOf: other), "retain this")
        XCTAssertEqual(try FileManager.default.destinationOfSymbolicLink(atPath: path.path), other.path)
    }
    func testReturningToUnchangedSelectionUsesItsOwnConfirmation() throws {
        let first = try inspect { try report() }
        let other = try confirmation().inspect(name: "authored-test", binding: binding.merging(["language": "other"]) { _, rhs in rhs },
            roots: [assets], allowReuse: true) { try report() }
        XCTAssertFalse(other.reused)
        let restored = try inspect { XCTFail("returning selection re-inspected"); return Report(identity: "bad") }
        XCTAssertTrue(restored.reused); XCTAssertEqual(first.value, restored.value)
    }
    func testUnrelatedDataWriteDoesNotInvalidateEmptyManagedState() throws {
        try FileManager.default.removeItem(at: source)
        let empty = try inspect { Report(identity: "no managed install") }
        try Data("new log data".utf8).write(to: root.appendingPathComponent("unrelated.log"))
        let restored = try inspect { XCTFail("unrelated log invalidated empty Mod state"); return Report(identity: "bad") }
        XCTAssertTrue(restored.reused); XCTAssertEqual(empty.value, restored.value)
    }
}
