// SPDX-License-Identifier: GPL-2.0-or-later
import XCTest
@testable import BBLauncher

final class LaunchPreparationProgressTests: XCTestCase {
    func testShaderWorkVisibleWithinNineteenPercent() {
        var p = LaunchPreparationProgress()
        p.consume(#"CPU preparation planned: {"backend":"fex"}"#)
        let history = #"Metal preparation work: {"kind":"shader-history","done":93,"total":285}"#
        p.consume(phase("candidate-scan"))
        p.consume(history)
        XCTAssertNil(p.itemCount)
        p.consume(phase("module-inputs"))
        p.consume(history)
        XCTAssertEqual(p.percent, 19)
        XCTAssertEqual(p.itemCount, "93 / 285")
        XCTAssertEqual(p.stageKey, "Checking shader history…")
        p.consume(#"Metal preparation work: {"kind":"shader-modules","done":130,"total":1663}"#)
        XCTAssertEqual(p.percent, 19)
        XCTAssertEqual(p.itemCount, "130 / 1663")
        p.consume(#"Metal preparation work: {"kind":"shader-modules","done":1664,"total":1663}"#)
        XCTAssertEqual(p.itemCount, "130 / 1663")
        p.consume(#"Metal preparation work: {"kind":"shader-modules","done":1300,"total":1663}"#)
        XCTAssertEqual(p.percent, 20)
        p.consume(#"Metal preparation phase: {"phase":"module-inputs","event":"end","outcome":"returned"}"#)
        XCTAssertEqual(p.percent, 21)
        XCTAssertNil(p.itemCount)
        p.consume(history)
        XCTAssertNil(p.itemCount)
    }

    func testLibraryPassBeforeCollectionKeepsCountsLive() {
        var p = LaunchPreparationProgress()
        p.consume(#"CPU preparation planned: {"backend":"fex"}"#)
        p.consume(phase("complete-pso"))
        p.consume(#"Metal preparation work: {"kind":"libraries","done":22,"total":22}"#)
        XCTAssertEqual(p.percent, 22)
        p.consume(#"Metal preparation work: {"kind":"collect","done":16,"total":2019}"#)
        XCTAssertEqual(p.percent, 22)
        XCTAssertEqual(p.itemCount, "16 / 2019")
        XCTAssertEqual(p.stageKey, "Checking pipeline inputs…")
    }

    func testIncrementalPipelinePhasesAdvanceTheExistingProgressUI() {
        for phase in ["new-pso-keys", "record-pso-keys", "repair-pso-keys"] {
            var progress = LaunchPreparationProgress()
            progress.consume("Metal preparation phase: {\"phase\":\"\(phase)\",\"event\":\"start\"}")
            XCTAssertEqual(progress.percent, 86)
            progress.consume("Metal preparation phase: {\"phase\":\"\(phase)\",\"event\":\"end\",\"outcome\":\"returned\"}")
            XCTAssertEqual(progress.percent, 93)
            XCTAssertFalse(progress.failed)
        }
    }

    func testMetalWorkProgressKeepsCollectionSeparateFromReadyPipelines() {
        var p = LaunchPreparationProgress()
        p.consume(phase("local-libraries"))
        p.consume("Metal preparation work: {\"kind\":\"libraries\",\"done\":50,\"total\":100}")
        XCTAssertEqual(p.percent, 10)
        p.consume(phase("complete-pso"))
        p.consume("Metal preparation work: {\"kind\":\"collect\",\"done\":100,\"total\":100}")
        XCTAssertEqual(p.percent, 88)
        p.consume("Metal preparation work: {\"kind\":\"libraries\",\"done\":50,\"total\":100}")
        XCTAssertEqual(p.percent, 89)
        p.consume("Metal preparation work: {\"kind\":\"pipelines\",\"done\":100,\"total\":100}")
        XCTAssertEqual(p.percent, 93); XCTAssertFalse(p.finished)
    }

    func testMalformedMetalWorkCannotMoveProgressOrFinishPreparation() {
        var p = LaunchPreparationProgress()
        p.consume(phase("complete-pso"))
        let before = p
        for value in ["{\"kind\":\"libraries\",\"done\":false,\"total\":1}",
                      "{\"kind\":\"libraries\",\"done\":2,\"total\":1}",
                      "{\"kind\":\"libraries\",\"done\":0,\"total\":0}",
                      "{\"kind\":\"unknown\",\"done\":1,\"total\":1}"] {
            p.consume("Metal preparation work: " + value)
            XCTAssertEqual(p, before)
        }
    }
    private func phase(_ name: String, _ event: String = "start", _ outcome: String = "returned") -> String {
        "Metal preparation phase: {\"phase\":\"\(name)\",\"event\":\"\(event)\",\"outcome\":\"\(outcome)\"}"
    }
    private let done = "Metal local preparation: {\"status\":\"prepared\"}"
    func testFEXMillionEntryProgressAndWarmCompletionUseSelectedBackend() {
        var p = LaunchPreparationProgress()
        p.consume("CPU preparation planned: {\"backend\":\"fex\"}")
        p.consume(done); XCTAssertEqual(p.percent, 25)
        p.consume("CPU preparation progress: {\"event\":\"compile-progress\",\"done\":1316774,\"total\":2633548,\"active\":1,\"capacity\":1,\"backend\":\"fex\"}")
        XCTAssertEqual(p.percent, 60); XCTAssertEqual(p.stageKey, "Compiling CPU code…")
        p.consume("CPU local preparation: {\"backend\":\"bbcpu\"}")
        XCTAssertEqual(p.percent, 60)
        p.consume("CPU local preparation: {\"backend\":\"fex\",\"processes\":{\"compiler\":0}}")
        XCTAssertEqual(p.percent, 100)
        p.consume("ARM GPU frontend ready symbols=327"); XCTAssertTrue(p.finished)

        var warm = LaunchPreparationProgress()
        warm.consume("CPU preparation planned: {\"backend\":\"fex\"}")
        warm.consume(done); XCTAssertEqual(warm.percent, 25)
        warm.consume("CPU local preparation: {\"backend\":\"fex\"}")
        XCTAssertEqual(warm.percent, 100) // Reuse need not emit compile-progress.
    }

    func testFEXBoundsDoNotExpandBBCPULimitsOrAcceptOtherBackend() {
        for backend in ["fex", "bbcpu"] {
            var p = LaunchPreparationProgress()
            p.consume("CPU preparation planned: {\"backend\":\"\(backend)\"}")
            let before = p
            let limit = backend == "fex" ? 4_000_000 : 8192
            for payload in [
                "{\"event\":\"compile-progress\",\"done\":1,\"total\":\(limit + 1),\"active\":1,\"capacity\":1}",
                "{\"event\":\"compile-progress\",\"done\":false,\"total\":2633548,\"active\":1,\"capacity\":1}",
                "{\"event\":\"compile-progress\",\"done\":2633549,\"total\":2633548,\"active\":1,\"capacity\":1}",
                "{\"event\":\"compile-progress\",\"done\":1,\"total\":2,\"active\":1,\"capacity\":1,\"backend\":\"other\"}"
            ] {
                p.consume("CPU preparation progress: " + payload); XCTAssertEqual(p, before)
            }
            p.consume("CPU preparation planned: {\"backend\":\"other\"}")
            XCTAssertEqual(p, before)
        }
    }
    func testCPUUsesOriginalProgressWithoutPrematureMetalCompletion() {
        var p = LaunchPreparationProgress()
        p.consume("CPU preparation planned: {\"backend\":\"bbcpu\"}")
        p.consume(done); XCTAssertEqual(p.percent, 25)
        p.consume("CPU preparation progress: {\"event\":\"compile-progress\",\"done\":192,\"total\":384,\"active\":2,\"capacity\":2}")
        XCTAssertEqual(p.percent, 60); XCTAssertEqual(p.stageKey, "Compiling CPU code…")
        p.consume("CPU preparation progress: {\"event\":\"compile-progress\",\"done\":200,\"total\":384,\"active\":1,\"capacity\":0}")
        XCTAssertEqual(p.stageKey, "Waiting for compiler memory…")
        p.consume("CPU local preparation: {\"backend\":\"bbcpu\"}"); XCTAssertEqual(p.percent, 100)
        p.consume("ARM GPU frontend ready symbols=327"); XCTAssertTrue(p.finished)
    }
    func testBadCPUProgressDoesNotBypassBounds() {
        var p = LaunchPreparationProgress(); p.consume("CPU preparation planned: {\"backend\":\"bbcpu\"}")
        let before = p
        for text in ["{}", "{\"event\":\"compile-progress\",\"done\":false,\"total\":2,\"active\":0,\"capacity\":0}",
                     "{\"event\":\"compile-progress\",\"done\":3,\"total\":2,\"active\":0,\"capacity\":0}",
                     "{\"event\":\"compile-progress\",\"done\":0,\"total\":384,\"active\":-1,\"capacity\":0}",
                     "{\"event\":\"compile-progress\",\"done\":0,\"total\":384,\"active\":\(StaticCompilationConcurrency.maximum + 1),\"capacity\":0}",
                     "{\"event\":\"compile-progress\",\"done\":0,\"total\":384,\"active\":0,\"capacity\":\(StaticCompilationConcurrency.maximum + 1)}"] {
            p.consume("CPU preparation progress: " + text); XCTAssertEqual(p, before)
        }
    }

    func testManualCompilationProgressUsesPickerHardwareCeiling() {
        let count = min(4, StaticCompilationConcurrency.maximum)
        for capacity in [count, 0] {
            var p = LaunchPreparationProgress()
            p.consume("CPU preparation planned: {\"backend\":\"bbcpu\"}")
            p.consume("CPU preparation progress: {\"event\":\"compile-progress\",\"done\":192,\"total\":384,\"active\":\(count),\"capacity\":\(capacity)}")
            XCTAssertEqual(p.percent, 60)
            // Pressure can stop new dispatch while existing workers finish.
            XCTAssertEqual(p.stageKey, capacity == 0 ? "Waiting for compiler memory…" : "Compiling CPU code…")
        }
    }

    func testNestedPhasesNeverReverseOrPrematurelyFinish() {
        var p = LaunchPreparationProgress()
        p.consume(phase("source-view")); XCTAssertEqual(p.percent, 20)
        p.consume(phase("source-view", "end")); XCTAssertEqual(p.percent, 45)
        p.consume(phase("static-catalog", "end")); XCTAssertEqual(p.percent, 75)
        p.consume(phase("complete-pso", "end")); XCTAssertEqual(p.percent, 93)
        p.consume(phase("game-preparation", "end")); XCTAssertEqual(p.percent, 93)
        p.consume(phase("archive-policy", "end")); XCTAssertEqual(p.percent, 93)
        XCTAssertFalse(p.finished)
        p.consume(phase("local-finalize", "end")); XCTAssertEqual(p.percent, 98)
        p.consume(done); XCTAssertEqual(p.percent, 100)
        XCTAssertFalse(p.finished) // Preparation ended; game still starting.
        p.consume("ARM GPU frontend ready symbols=327"); XCTAssertTrue(p.finished)
    }

    func testFailedPhaseCannotTurnIntoSuccessFromLaterOutput() {
        for error in [phase("source-view", "end", "raised"), "Metal local preparation failed: source changed",
                      "Metal local preparation stage failed: damaged library", "Image/link preparation failed: changed output",
                      "Unsupported game files: version 1.00"] {
            var p = LaunchPreparationProgress()
            p.consume(phase("source-view")); p.consume(error)
            p.consume(done); p.consume("ARM GPU frontend ready symbols=327")
            XCTAssertTrue(p.failed); XCTAssertFalse(p.finished); XCTAssertLessThan(p.percent, 100)
        }
    }

    func testMalformedUnknownAndOrdinaryLogsDoNotMoveProgress() {
        var p = LaunchPreparationProgress()
        for line in ["GPU core ready", phase("unknown"), phase("source-view", "unexpected"),
                     "Metal preparation phase: {}", "Metal preparation phase: []",
                     "Metal preparation phase: invalid", "Metal local preparation: {\"status\":\"failed\"}",
                     "Metal preparation phase: " + String(repeating: " ", count: 4097)] {
            p.consume(line)
        }
        XCTAssertEqual(p, LaunchPreparationProgress())
    }

    func testImageResultAndFailureClassificationUseActualProtocol() {
        for status in ["built", "reused"] {
            var p = LaunchPreparationProgress()
            p.consume("Image/link preparation: {\"status\":\"\(status)\"}")
            XCTAssertEqual(p.percent, 2)
            XCTAssertFalse(p.finished)
            p.consume(phase("local-libraries", "end"))
            p.consume("Image/link preparation: {\"status\":\"reused\"}")
            XCTAssertEqual(p.percent, 15)
        }
        XCTAssertFalse(LaunchPreparationProgress.isFailure("Image/link preparation: {\"status\":\"reused\"}"))
        XCTAssertFalse(LaunchPreparationProgress.isFailure("ordinary log mentions Unsupported game files:"))
        XCTAssertTrue(LaunchPreparationProgress.isFailure("Unsupported game files: bad version"))
    }

    func testFastCachedPathMaySkipStages() {
        var p = LaunchPreparationProgress()
        p.consume(phase("game-preparation")); p.consume(phase("game-preparation", "end"))
        XCTAssertEqual(p.percent, 93)
        p.consume(done); XCTAssertEqual(p.percent, 100)
    }

    func testF3RestartsProgressAfterFinishedAndFailedStates() {
        for failed in [false, true] {
            var p = LaunchPreparationProgress()
            p.consume(failed ? phase("source-view", "end", "raised") : done)
            p.consume("ARM GPU frontend ready symbols=327")
            p.consume("Runtime: previous game exited; preparing supervised restart")
            XCTAssertEqual(p, LaunchPreparationProgress())
            p.consume(phase("archive-policy")); XCTAssertEqual(p.percent, 2)
        }
    }

    func testSupportedSourceFallbackCompletesOnlyPreparation() {
        var p = LaunchPreparationProgress()
        p.consume("Metal local preparation: {\"status\":\"source-fallback\"}")
        XCTAssertEqual(p.percent, 100); XCTAssertEqual(p.stageKey, "Starting game…")
        XCTAssertFalse(p.finished)
    }

    func testNativeReadyBeforePreparationReportCannotFinish() {
        var p = LaunchPreparationProgress()
        p.consume("ARM GPU frontend ready symbols=327")
        XCTAssertEqual(p.percent, 0); XCTAssertFalse(p.finished)
    }

    func testProgressLabelsHaveBothChineseTranslations() {
        for language in ["zh-Hans", "zh-Hant"] {
            for key in ["Preparing game…", "Preparing game resources…", "Indexing game resources…",
                        "Preparing Metal libraries…", "Starting game…", "Preparation failed", "Launch preparation"] {
                XCTAssertNotEqual(L10n.key(key, language: language), key)
            }
        }
    }
}
