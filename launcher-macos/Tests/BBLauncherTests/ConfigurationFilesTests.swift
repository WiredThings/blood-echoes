import XCTest
@testable import BBLauncher

final class ConfigurationFilesTests: XCTestCase {
    private var root: URL!

    override func setUpWithError() throws {
        root = URL(fileURLWithPath: "/private/tmp/bb-config-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    override func tearDownWithError() throws { try FileManager.default.removeItem(at: root) }

    private func pin(_ url: URL) throws -> [String] {
        let attributes = try FileManager.default.attributesOfItem(atPath: url.path)
        return [String(describing: attributes[.systemFileNumber]), String(describing: attributes[.modificationDate]),
                String(describing: attributes[.creationDate]), String(decoding: try Data(contentsOf: url), as: UTF8.self)]
    }

    func testRepeatedUnchangedIniPreservesBytesAndFileIdentity() throws {
        let url = root.appendingPathComponent("bbport.ini")
        let original = "# keep formatting\r\n  show_fps = 0\r\nshow_fps=1\r\nunknown = keep"
        try Data(original.utf8).write(to: url)
        let before = try pin(url)
        for _ in 0..<100 {
            let ini = IniFile.load(url)
            XCTAssertFalse(try ConfigurationFiles.writeIfChanged(Data(ini.text(applying: [("show_fps", "1")]).utf8), to: url))
        }
        XCTAssertEqual(try pin(url), before)
    }

    func testRealIniEditUpdatesDuplicatesAndKeepsOtherSettings() throws {
        let url = root.appendingPathComponent("bbport.ini")
        try Data("show_fps=0\nshow_fps=1\nunknown = keep\npad.r1=custom\n".utf8).write(to: url)
        let ini = IniFile.load(url)
        XCTAssertTrue(try ConfigurationFiles.writeIfChanged(Data(ini.text(applying: [("show_fps", "0")]).utf8), to: url))
        let updated = IniFile.load(url)
        XCTAssertEqual(updated.lines.filter { $0 == "show_fps=0" }.count, 2)
        XCTAssertEqual(updated.values["pad.r1"], "custom")
        XCTAssertEqual(updated.values["unknown"], "keep")
    }

    func testSaveUsesFreshMenuDataAndOnlyAddsMissingManagedKeys() throws {
        let url = root.appendingPathComponent("bbport.ini")
        try Data("show_fps=0\n".utf8).write(to: url)
        _ = IniFile.load(url)
        try Data("show_fps=0\npad.r1=menu-choice\nunknown=menu-update\n".utf8).write(to: url, options: .atomic)
        let current = IniFile.load(url)
        let text = current.text(applying: [("show_fps", "1"), ("preset", "3")])
        try ConfigurationFiles.writeIfChanged(Data(text.utf8), to: url)
        XCTAssertEqual(IniFile.load(url).values, ["show_fps": "1", "preset": "3", "pad.r1": "menu-choice", "unknown": "menu-update"])
    }

    func testUnchangedJsonKeepsFormattingUnknownFieldsAndFileIdentity() throws {
        let url = root.appendingPathComponent("mods.json")
        try Data("{\"note\":\"keep\",\"disabled\":[],\"order\":[\"A\",\"B\"]}".utf8).write(to: url)
        let before = try pin(url)
        for _ in 0..<100 {
            XCTAssertFalse(try ConfigurationFiles.writeJSON(["order": ["A", "B"], "disabled": []], to: url))
        }
        XCTAssertEqual(try pin(url), before)
    }

    func testJsonSelectionOrderAndSwitchChangesArePersistedWithoutDroppingUnknownFields() throws {
        let url = root.appendingPathComponent("mods.json")
        try Data("{\"order\":[\"A\",\"B\"],\"disabled\":[],\"future\":{\"value\":17}}".utf8).write(to: url)
        XCTAssertTrue(try ConfigurationFiles.writeJSON(["order": ["B", "A"], "disabled": ["A"]], to: url))
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
        XCTAssertEqual(object["order"] as? [String], ["B", "A"])
        XCTAssertEqual(object["disabled"] as? [String], ["A"])
        XCTAssertEqual((object["future"] as? [String: Int])?["value"], 17)
        XCTAssertFalse(try ConfigurationFiles.writeJSON(["order": ["B", "A"], "disabled": ["A"]], to: url))
    }

    func testFirstWriteCreatesParentAndReportsFailure() throws {
        let url = root.appendingPathComponent("new/settings/patches.json")
        XCTAssertTrue(try ConfigurationFiles.writeJSON(["enabled": [], "disabled": []], to: url))
        XCTAssertFalse(try ConfigurationFiles.writeJSON(["enabled": [], "disabled": []], to: url))
        let file = root.appendingPathComponent("not-a-directory")
        try Data([1]).write(to: file)
        XCTAssertThrowsError(try ConfigurationFiles.writeIfChanged(Data([2]), to: file.appendingPathComponent("settings.ini")))
        XCTAssertEqual(try Data(contentsOf: file), Data([1]))
    }
}
