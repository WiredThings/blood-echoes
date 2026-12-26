import XCTest
@testable import BBLauncher

final class CacheMaintenanceTests: XCTestCase {
    @MainActor func testPrivateWorkerAndPlayHandoff() async throws {
        let repo = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: repo) }
        let exe = repo.appendingPathComponent("python/bin/python3")
        try FileManager.default.createDirectory(at: exe.deletingLastPathComponent(), withIntermediateDirectories: true)
        let code = """
        #!/bin/bash
        [[ -z "$BB_THD_TOKEN" && -z "$PYTHONPATH" && "$4" == --idle-maintenance ]] || exit 5
        echo start >> events
        read -r x
        echo end >> events
        """
        try code.write(to: exe, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: exe.path)
        let manager = CacheMaintenance()
        defer { manager.stop() }
        let file = repo.appendingPathComponent("events")
        let env = ["BB_THD_TOKEN": "fake", "PYTHONPATH": "invalid", "BB_MTL_DIRECT_COPY": "1"]
        let filtered = CacheMaintenance.environment(env, repo: repo)
        XCTAssertEqual(filtered["BB_MTL_DIRECT_COPY"], "1")
        XCTAssertNil(filtered["BB_THD_TOKEN"])
        manager.schedule { (repo, env) }
        manager.schedule { (repo, env) }
        for _ in 0..<120 where !FileManager.default.fileExists(atPath: file.path) {
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        var launches = 0
        manager.yieldForPlay { launches += 1 }
        manager.yieldForPlay { launches += 1 }
        for _ in 0..<60 where launches == 0 { try await Task.sleep(nanoseconds: 50_000_000) }
        XCTAssertEqual(launches, 1)
        XCTAssertEqual(try String(contentsOf: file), "start\nend\n")
    }
}
