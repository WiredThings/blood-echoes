import XCTest
@testable import BBLauncher

final class ModPreparationRequestTests: XCTestCase {
    var environment: [String: String] {
        ["PYTHON": "/usr/bin/python3", "BB_RENDERER": "metal", "BB_GAME_DIR": "/game",
         "BB_DATA_DIR": "/data", "BB_MODS_DIR": "/mods", "BB_MODS_CONFIG": "/data/mods.json",
         "BB_MODS_ENABLED": "1", "BB_CHINESE_SOURCE": "official", "PATH": "/usr/bin:/bin"]
    }
    func request(_ environment: [String: String], configuration: Data? = Data("selection".utf8), revision: UInt64 = 0) -> ModPreparationRequest? {
        .make(repository: URL(fileURLWithPath: "/stage"), environment: environment,
              configuration: configuration, sourceRevisions: [revision])
    }
    func testUsesSameOriginalModEntryAndOnlyItsDependencyEnvironment() throws {
        var env = environment
        env["BB_THD_TOKEN"] = "secret"; env["DYLD_INSERT_LIBRARIES"] = "/unrelated"
        let value = try XCTUnwrap(request(env))
        XCTAssertEqual(value.arguments, ["/stage/native-runtime-tools/image_preparation_products.py", "--prepare-mods", "/game",
                                         "--out", "/data/out", "--mods-dir", "/mods", "--config", "/data/mods.json", "--enabled", "1"])
        XCTAssertNil(value.environment["BB_THD_TOKEN"]); XCTAssertNil(value.environment["DYLD_INSERT_LIBRARIES"])
    }
    func testUnrelatedSettingsCannotRescheduleModWork() {
        var env = environment
        for key in ["BB_FPS", "BB_UPSCALER", "BB_MTL_PRECISE_RESIDENCY", "BB_PATCHES_CONFIG", "BB_ONLINE", "BB_CPU_BACKEND"] {
            env[key] = "changed"
        }
        XCTAssertEqual(request(environment), request(env))
        XCTAssertNotEqual(request(env), request(env, configuration: Data("reordered selection".utf8)))
        XCTAssertNotEqual(request(env), request(env, revision: 1))
    }
    func testOnlyActualModSelectionReschedulesForConfigurationChanges() throws {
        let original = Data(#"{"order":["A","B"],"disabled":["C","D"],"note":"old"}"#.utf8)
        let metadata = Data("{\n\"note\":\"new\",\"disabled\":[\"D\",\"C\",\"C\"],\"order\":[\"A\",\"C\",\"A\",\"B\"],\"future\":17}".utf8)
        XCTAssertEqual(request(environment, configuration: original), request(environment, configuration: metadata))
        XCTAssertNotEqual(request(environment, configuration: original),
                          request(environment, configuration: Data(#"{"order":["B","A"],"disabled":["C","D"]}"#.utf8)))
        XCTAssertNotEqual(request(environment, configuration: original),
                          request(environment, configuration: Data(#"{"order":["A","B"],"disabled":["B","C","D"]}"#.utf8)))
        XCTAssertEqual(request(environment, configuration: nil), request(environment, configuration: Data("{}".utf8)))
    }
    func testInvalidConfigurationCannotBecomeAConfirmedEmptySelection() {
        let empty = request(environment, configuration: Data("{}".utf8))
        for text in ["invalid", "null", #"{"order":17}"#, #"{"disabled":[false]}"#, #"{"order":null}"#] {
            XCTAssertNotEqual(request(environment, configuration: Data(text.utf8)), empty)
        }
        XCTAssertNotEqual(request(environment, configuration: Data("invalid-A".utf8)),
                          request(environment, configuration: Data("invalid-B".utf8)))
    }
    func testSelectionKeepsPythonExactUnicodeNames() {
        let composed = "\u{00e9}", decomposed = "e\u{0301}"
        let first = try! JSONSerialization.data(withJSONObject: ["order": [composed, decomposed], "disabled": [composed]])
        let equivalent = try! JSONSerialization.data(withJSONObject: ["order": [decomposed], "disabled": [composed]])
        let different = try! JSONSerialization.data(withJSONObject: ["order": [composed], "disabled": [decomposed]])
        XCTAssertEqual(request(environment, configuration: first), request(environment, configuration: equivalent))
        XCTAssertNotEqual(request(environment, configuration: first), request(environment, configuration: different))
    }
    func testDisabledGeneralModsStillKeepChineseLastAndOtherwiseNeedNoPlan() throws {
        var env = environment; env["BB_MODS_ENABLED"] = "0"
        XCTAssertNil(request(env))
        env["BB_CHINESE_SOURCE"] = "community"; env["BB_CHINESE_LANGUAGE"] = "11"; env["BB_CHINESE_TRANSLATION_DIR"] = "/chinese"
        let value = try XCTUnwrap(request(env))
        XCTAssertEqual(Array(value.arguments.suffix(2)), ["--last-mod", "/chinese"])
        XCTAssertEqual(request(env, configuration: Data("a".utf8)), request(env, configuration: Data("b".utf8)))
        env["BB_CHINESE_LANGUAGE"] = "unsupported"; XCTAssertNil(request(env))
    }
    func testMissingSelectionAndNonMetalDoNotRunOtherBackend() {
        var env = environment; env["BB_GAME_DIR"] = ""; XCTAssertNil(request(env))
        env = environment; env["BB_RENDERER"] = "vulkan"; XCTAssertNil(request(env))
    }
    func testOutputInsideModInputsKeepsOriginalOnDemandFallbackInsteadOfAnIdleLoop() {
        for path in ["/data", "/data/out", "/"] {
            var env = environment; env["BB_MODS_DIR"] = path; XCTAssertNil(request(env))
        }
        var env = environment; env["BB_MODS_DIR"] = "/data/mods"; XCTAssertNotNil(request(env))
    }
}

@MainActor
final class ModPreparationTests: XCTestCase {
    private lazy var directory: URL = {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("bb-mod-plan-\(UUID().uuidString)")
        try! FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        return root
    }()
    private func request(_ revision: UInt64) -> ModPreparationRequest {
        var env = ModPreparationRequestTests().environment
        env["BB_DATA_DIR"] = directory.path
        return ModPreparationRequestTests().request(env, revision: revision)!
    }
    private func waitUntil(_ condition: @escaping () -> Bool, timeout: TimeInterval = 2) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while !condition() {
            if Date() >= deadline { XCTFail("preparation condition timed out"); return }
            try await Task.sleep(nanoseconds: 5_000_000)
        }
    }
    func testRapidEditsCoalesceAndPlayFlushDoesNotStartDuplicate() async throws {
        let worker = ModPreparation(delay: 1_000_000_000, runner: { _, _ in
            ModPreparationResult(status: 0, seconds: 0, output: "", temporaryViewRemoved: false)
        })
        defer { worker.stop() }
        for revision in 0..<100 { worker.update(request(UInt64(revision))) }
        XCTAssertEqual(worker.starts, 0); XCTAssertTrue(worker.pending)
        worker.flush(); worker.flush()
        try await waitUntil { !worker.pending }
        XCTAssertEqual(worker.starts, 1)
        worker.update(request(99)); worker.flush(); XCTAssertEqual(worker.starts, 1)
    }
    func testNewEditWaitsForOlderAttemptAndOnlyLatestCompletes() async throws {
        actor Gate {
            var continuation: CheckedContinuation<Void, Never>?
            func wait() async { await withCheckedContinuation { continuation = $0 } }
            func release() { continuation?.resume(); continuation = nil }
            var waiting: Bool { continuation != nil }
        }
        let gate = Gate()
        let worker = ModPreparation(delay: 0, runner: { request, _ in
            if request.sourceRevisions == [0] { await gate.wait() }
            return ModPreparationResult(status: 0, seconds: 0, output: "", temporaryViewRemoved: false)
        })
        defer { worker.stop() }
        worker.update(request(0)); worker.flush()
        while !(await gate.waiting) { try await Task.sleep(nanoseconds: 5_000_000) }
        for revision in 1...30 { worker.update(request(UInt64(revision))) }
        XCTAssertEqual(worker.starts, 1); XCTAssertTrue(worker.pending)
        await gate.release(); try await waitUntil { !worker.pending }
        XCTAssertEqual(worker.starts, 2); XCTAssertEqual(worker.staleCompletions, 1)
    }
    func testFailureFallsBackWithoutAnAutomaticRetryLoop() async throws {
        let worker = ModPreparation(delay: 0, runner: { _, _ in
            ModPreparationResult(status: 1, seconds: 0, output: "original inspector failed", temporaryViewRemoved: false)
        })
        defer { worker.stop() }
        worker.update(request(0)); worker.flush(); try await waitUntil { !worker.pending }
        worker.update(request(0)); worker.flush()
        XCTAssertEqual(worker.starts, 1); XCTAssertEqual(worker.lastResult?.status, 1)
        worker.update(request(1)); worker.flush(); try await waitUntil { !worker.pending }
        XCTAssertEqual(worker.starts, 2)
    }
    func testQuitCancelsOnlyPendingOwnedWorkAndNoNewRequestsStart() async throws {
        let worker = ModPreparation(delay: 1_000_000_000, runner: { _, _ in
            XCTFail("stopped preparation ran"); return ModPreparationResult(status: 1, seconds: 0, output: "", temporaryViewRemoved: false)
        })
        worker.update(request(0)); worker.stop(); worker.update(request(1)); worker.flush()
        try await Task.sleep(nanoseconds: 10_000_000); XCTAssertEqual(worker.starts, 0)
    }
}

final class ModPreparationWorkerTests: XCTestCase {
    func testOnlyFreshUnpublishedOwnViewIsReleasedAndSourcesAndCachedViewsStay() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("bb-mod-worker-\(UUID().uuidString)").resolvingSymlinksInPath()
        defer { try? FileManager.default.removeItem(at: root) }
        let repo = root.appendingPathComponent("repo"), data = root.appendingPathComponent("data")
        let tools = repo.appendingPathComponent("native-runtime-tools"), out = data.appendingPathComponent("out")
        let game = root.appendingPathComponent("game")
        for url in [tools, out, game] { try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true) }
        let source = game.appendingPathComponent("keep"); try Data("original source".utf8).write(to: source)
        let old = out.appendingPathComponent("mod-game-old"); try FileManager.default.createDirectory(at: old, withIntermediateDirectories: true)
        let cached = data.appendingPathComponent("arm64-runtime-work/mod-views/generations/known/mod-game-cached")
        try FileManager.default.createDirectory(at: cached, withIntermediateDirectories: true)
        let script = tools.appendingPathComponent("image_preparation_products.py")
        let env = ["PYTHON": "/usr/bin/python3", "BB_RENDERER": "metal", "BB_GAME_DIR": game.path,
                   "BB_DATA_DIR": data.path, "BB_MODS_DIR": "/unused", "BB_MODS_CONFIG": "/unused.json", "BB_MODS_ENABLED": "1"]
        let request = try XCTUnwrap(ModPreparationRequest.make(repository: repo, environment: env, configuration: nil, sourceRevisions: []))
        for mode in ["fresh", "old", "cached", "source", "failed"] {
            let python = """
            import json,pathlib,sys,tempfile
            mode=\(String(reflecting: mode))
            out=pathlib.Path(sys.argv[sys.argv.index('--out')+1])
            if mode in ('fresh','failed'):
                view=pathlib.Path(tempfile.mkdtemp(prefix='mod-game-',dir=out))
                (view/'source-link').symlink_to(\(String(reflecting: source.path)))
            else:
                view=pathlib.Path({'old':\(String(reflecting: old.path)),'cached':\(String(reflecting: cached.path)),'source':\(String(reflecting: game.path))}[mode])
            print('Mod view preparation: '+json.dumps({'view_published':mode=='cached','view_reused':False}))
            print(view)
            sys.exit(1 if mode=='failed' else 0)
            """
            try Data(python.utf8).write(to: script)
            let result = ModPreparationResult.run(request, control: ModPreparationControl())
            XCTAssertEqual(result.status, mode == "failed" ? 1 : 0)
            XCTAssertEqual(result.temporaryViewRemoved, mode == "fresh", mode)
            XCTAssertEqual(try Data(contentsOf: source), Data("original source".utf8))
            XCTAssertTrue(FileManager.default.fileExists(atPath: old.path))
            XCTAssertTrue(FileManager.default.fileExists(atPath: cached.path))
        }
    }
}

final class PendingPlayTests: XCTestCase {
    func testAlreadyPreparedSavesSurviveInputAndModWaits() {
        let saves = PreparedGameSaves(user: URL(fileURLWithPath: "/private/isolated-user"), online: false)
        let pending = PendingPlay.prepared(saves)
        XCTAssertEqual(pending.next(canPlay: false, checkingInputs: true, preparingMods: false), .wait)
        XCTAssertEqual(pending.next(canPlay: true, checkingInputs: false, preparingMods: true), .flushModPreparation)
        XCTAssertEqual(pending.next(canPlay: true, checkingInputs: false, preparingMods: false), .launch(saves))
    }

    func testSaveOperationKeepsPlayWaitingAndInvalidatesPreviouslyPreparedSaves() {
        let saves = PreparedGameSaves(user: URL(fileURLWithPath: "/private/isolated-user"), online: false)
        let pending = PendingPlay.prepared(saves)
        XCTAssertEqual(pending.next(canPlay: false, checkingInputs: false, preparingMods: false, saving: true), .wait)
        let afterRestore = pending.savesNeedPreparation
        XCTAssertEqual(afterRestore.next(canPlay: true, checkingInputs: false, preparingMods: true), .flushModPreparation)
        XCTAssertEqual(afterRestore.next(canPlay: true, checkingInputs: false, preparingMods: false), .prepareSaves)
    }

    func testFirstPlayPreparesSavesAndTerminalInputFailureCancels() {
        XCTAssertEqual(PendingPlay.inputs.next(canPlay: true, checkingInputs: false, preparingMods: false), .prepareSaves)
        let saves = PreparedGameSaves(user: URL(fileURLWithPath: "/private/isolated-user"), online: false)
        XCTAssertEqual(PendingPlay.prepared(saves).next(canPlay: false, checkingInputs: false, preparingMods: false), .cancel)
    }
}
