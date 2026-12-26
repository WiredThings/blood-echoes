import XCTest
@testable import BBLauncher

final class ModSelectionTests: XCTestCase {
    func testActualFolderIsNotDisabledByDifferentCanonicalSpellingInJson() throws {
        let root = URL(fileURLWithPath: "/private/tmp/bb-mod-selection-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        try FileManager.default.createDirectory(at: root.appendingPathComponent("Caf\u{e9}/dvdroot_ps4"),
                                               withIntermediateDirectories: true)
        let actual = try XCTUnwrap(FileManager.default.contentsOfDirectory(atPath: root.path).first)
        let other = actual.utf8.elementsEqual(actual.precomposedStringWithCanonicalMapping.utf8)
            ? actual.decomposedStringWithCanonicalMapping : actual.precomposedStringWithCanonicalMapping
        XCTAssertEqual(actual, other) // The old Swift Set<String> test matched.
        XCTAssertNotEqual(Data(actual.utf8), Data(other.utf8))
        let json = try JSONSerialization.data(withJSONObject: ["disabled": [other], "order": [String]()])
        let url = root.appendingPathComponent("mods.json")
        try json.write(to: url)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: [String]])
        let rows = ModSelection.entries(available: [actual], order: object["order"]!, disabled: object["disabled"]!)
        XCTAssertEqual(rows.map { Data($0.name.utf8) }, [Data(actual.utf8)])
        XCTAssertEqual(rows.map(\.isOn), [true])
    }

    func testUnavailableCanonicalSpellingInSavedOrderDoesNotReorderRealFolder() {
        let actual = "Caf\u{e9}", other = "Cafe\u{301}"
        let rows = ModSelection.entries(available: ["A", actual], order: [other], disabled: [])
        XCTAssertEqual(rows.map { Data($0.name.utf8) }, [Data("A".utf8), Data(actual.utf8)])
    }

    func testByteDistinctNamesAreNotDeduplicatedByCanonicalEquality() {
        let first = "Caf\u{e9}", second = "Cafe\u{301}"
        let rows = ModSelection.entries(available: [first, second], order: [second], disabled: [first])
        XCTAssertEqual(rows.map { Data($0.name.utf8) }, [Data(second.utf8), Data(first.utf8)])
        XCTAssertEqual(rows.map(\.isOn), [true, false])
    }

    func testDisplayedRowsAndReorderingUseExactFolderIdentity() {
        let first = ModEntry(name: "Caf\u{e9}", isOn: true)
        let second = ModEntry(name: "Cafe\u{301}", isOn: true)
        XCTAssertEqual(first.name, second.name)
        XCTAssertNotEqual(first.id, second.id)
        XCTAssertNotEqual([first, second], [second, first])
    }

    func testOrdinarySelectionKeepsSavedOrderAndAppendsNewFolders() {
        let rows = ModSelection.entries(available: ["A", "B", "C"], order: ["B", "missing", "B", "A"],
                                        disabled: ["A", "A", "missing"])
        XCTAssertEqual(rows.map(\.name), ["B", "A", "C"])
        XCTAssertEqual(rows.map(\.isOn), [true, false, true])
    }
}
