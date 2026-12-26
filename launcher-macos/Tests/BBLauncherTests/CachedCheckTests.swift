import XCTest
@testable import BBLauncher

final class CachedCheckTests: XCTestCase {
    func testCachedResultChangesDisplayLanguageWithoutReadingInputsAgain() {
        let check = Check(level: .ok, key: "Bloodborne %@, version %@", arguments: ["CUSA03173", "01.09"])
        XCTAssertEqual(check.localizedMessage(language: "en"), "Bloodborne CUSA03173, version 01.09")
        let chinese = check.localizedMessage(language: "zh-Hans")
        XCTAssertTrue(chinese.contains("血源")); XCTAssertTrue(chinese.contains("CUSA03173"))
        XCTAssertTrue(check.allowsPlay)
    }
    func testLiteralErrorsAndReplacementKeepTheirOriginalMeaning() {
        var check = Check(level: .error, key: "No eboot.bin in the folder")
        XCTAssertFalse(check.allowsPlay)
        check.message = "literal helper error"
        XCTAssertEqual(check.localizedMessage(language: "en"), "literal helper error")
        XCTAssertEqual(check.localizedMessage(language: "zh-Hans"), "literal helper error")
    }
}
