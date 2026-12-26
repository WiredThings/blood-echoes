import XCTest
@testable import BBLauncher

final class LaunchInputEventsTests: XCTestCase {
    func testRepeatedConsumptionDoesNotRecheckConfirmedInputs() {
        var state = LaunchInputRevisions()
        func consume() {
            for domain in LaunchInputDomain.allCases where state.needsCheck(domain) {
                let revision = state.begin(domain)
                XCTAssertTrue(state.complete(domain, revision: revision))
            }
        }
        consume()
        for _ in 0..<100 { consume() }
        XCTAssertEqual(state.checks.values.reduce(0, +), LaunchInputDomain.allCases.count)
        state.changed([.mods])
        consume()
        XCTAssertEqual(state.checks[.mods], 2)
        XCTAssertEqual(state.checks[.game], 1)
        XCTAssertEqual(state.checks[.uiMod], 1)
    }

    func testLateCompletionCannotConfirmChangedInputs() {
        var state = LaunchInputRevisions()
        let revision = state.begin(.uiMod)
        state.changed([.uiMod])
        XCTAssertFalse(state.complete(.uiMod, revision: revision))
        XCTAssertTrue(state.needsCheck(.uiMod))
        XCTAssertTrue(state.complete(.uiMod, revision: state.begin(.uiMod)))
        XCTAssertFalse(state.needsCheck(.uiMod))
    }

    func testEventRoutingDoesNotTurnUnrelatedSettingsIntoContentChanges() {
        let routes: [LaunchInputDomain: [String]] = [.game: ["/game/eboot.bin"], .uiMod: ["/game/menu"], .mods: ["/mods"]]
        func affected(_ path: String) -> Set<LaunchInputDomain> {
            LaunchInputMonitor.affected([.init(path: path, historyLost: false)], routes: routes)
        }
        XCTAssertEqual(affected("/game/menu/title.gfx"), [.uiMod])
        XCTAssertEqual(affected("/mods/a/parts/item.bin"), [.mods])
        XCTAssertTrue(affected("/mods-other/a").isEmpty)
        XCTAssertTrue(affected("/settings/ui-language.json").isEmpty)
        XCTAssertEqual(affected("/game"), [.game, .uiMod])
        XCTAssertEqual(LaunchInputMonitor.affected([.init(path: "/", historyLost: true)], routes: routes), Set(routes.keys))
    }

    func testRealEventsDetectAtomicReplacementAndMissingDirectoryCreation() throws {
        let root = URL(fileURLWithPath: "/private/tmp").appendingPathComponent("bb-launch-input-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let watched = root.appendingPathComponent("external-mods")
        let game = root.appendingPathComponent("eboot.bin")
        try Data([1]).write(to: game)
        let monitor = LaunchInputMonitor()
        defer { monitor.stop(); try? FileManager.default.removeItem(at: root) }
        monitor.start(routes: [.mods: [watched], .game: [game]]) {}
        XCTAssertTrue(monitor.isAvailable)
        _ = monitor.takeChanges(flush: true)
        try FileManager.default.createDirectory(at: watched.appendingPathComponent("new/parts"), withIntermediateDirectories: true)
        try Data([2]).write(to: game, options: .atomic)
        var changed = Set<LaunchInputDomain>()
        let until = Date().addingTimeInterval(5)
        repeat {
            changed.formUnion(monitor.takeChanges(flush: true))
            if changed == [.mods, .game] { break }
            Thread.sleep(forTimeInterval: 0.05)
        } while Date() < until
        XCTAssertEqual(changed, [.mods, .game])
        Thread.sleep(forTimeInterval: 0.25)
        _ = monitor.takeChanges(flush: true)
        XCTAssertTrue(monitor.takeChanges(flush: true).isEmpty)
    }

    func testRetargetedSelectedLinkInvalidatesConfirmation() throws {
        let root = URL(fileURLWithPath: "/private/tmp/bb-launch-link-\(UUID().uuidString)")
        let first = root.appendingPathComponent("first"), second = root.appendingPathComponent("second")
        let link = root.appendingPathComponent("selected")
        for dir in [first, second] { try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true) }
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: first)
        let monitor = LaunchInputMonitor()
        defer { monitor.stop(); try? FileManager.default.removeItem(at: root) }
        monitor.start(routes: [.game: [link.appendingPathComponent("eboot.bin")]]) {}
        XCTAssertTrue(monitor.isAvailable)
        Thread.sleep(forTimeInterval: 0.2)
        _ = monitor.takeChanges(flush: true)
        try FileManager.default.removeItem(at: link)
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: second)
        let until = Date().addingTimeInterval(5)
        var changed = Set<LaunchInputDomain>()
        repeat {
            changed.formUnion(monitor.takeChanges(flush: true))
            if changed.contains(.game) { break }
            Thread.sleep(forTimeInterval: 0.05)
        } while Date() < until
        XCTAssertTrue(changed.contains(.game))
    }
}
