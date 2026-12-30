// SPDX-License-Identifier: GPL-2.0-or-later
// Launcher state: settings, checks, mods and patches, and the running game (Process).
import AppKit
import Foundation

struct ModEntry: Identifiable, Equatable {
    let name: String
    var isOn: Bool
    let id: Data

    init(name: String, isOn: Bool) {
        self.name = name
        self.isOn = isOn
        id = Data(name.utf8)
    }
}

struct PreparedGameSaves: Equatable {
    let user: URL
    let online: Bool
}

enum PendingPlay: Equatable {
    case inputs
    case prepared(PreparedGameSaves)

    enum Next: Equatable {
        case wait, cancel, flushModPreparation, prepareSaves
        case launch(PreparedGameSaves)
    }

    var savesNeedPreparation: Self { .inputs }

    func next(canPlay: Bool, checkingInputs: Bool, preparingMods: Bool, saving: Bool = false) -> Next {
        if saving { return .wait }
        guard canPlay else { return checkingInputs ? .wait : .cancel }
        if preparingMods { return .flushModPreparation }
        switch self {
        case .inputs: return .prepareSaves
        case .prepared(let saves): return .launch(saves)
        }
    }
}

struct PatchEntry: Identifiable, Equatable {
    let key: String
    let title: String
    let subtitle: String
    let note: String?
    let enabledByDefault: Bool
    var isOn: Bool
    var id: String { key }
}

struct LogLine: Identifiable {
    let id: Int
    let text: String
}

/// What the started process is: the game (run.sh) or an update (tools/macos/update.sh).
enum Job: Equatable {
    case game
    case update
}

enum RunState: Equatable {
    case idle
    case running
    case stopping
    case exited(status: Int32, bySignal: Bool)
    case failed(String)
}

@MainActor
final class LauncherModel: ObservableObject {
    static let shared = LauncherModel()

    static let maxLogLines = 5000
    let onlineController = OnlineController()
    @Published var saveBusy = false
    @Published var saveStatus = ""
    @Published var saveBackups: [SaveBackup] = []
    @Published var quickCheckpoints: [QuickCheckpoint] = []
    @Published var currentGameSave: SaveSummary?
    @Published var saveRefreshing = false
    @Published var saveReadError = ""
    @Published var saveCleanupStatus = ""
    var cloudSyncTimedOut = false
    @Published var cloudSaveStatus = ""
    @Published var cloudSaveConflicts: [CloudSaveVersion] = []
    var saveRefreshID = UUID()

    @Published var prefs: LauncherPrefs {
        didSet { prefsChanged(from: oldValue) }
    }
    /// Persist edits while idle; startup still synchronously commits the final state.
    @Published var game = GameSettings() {
        didSet { if game != oldValue { scheduleIniSave() } }
    }
    @Published var mods: [ModEntry] = [] {
        didSet {
            if maySaveEditedConfiguration && mods != oldValue {
                saveModProfile(); scheduleModPreparation()
            }
        }
    }
    @Published var patches: [PatchEntry] = [] {
        didSet { if maySaveEditedConfiguration && patches != oldValue { savePatchProfile() } }
    }

    @Published private(set) var repoCheck = Check(level: .error, message: "")
    @Published private(set) var gameCheck = Check(level: .error, message: "")
    @Published private(set) var uiModStatus = UIModStatus()
    @Published private(set) var uiModBusy = false
    @Published private(set) var chineseTranslationBusy = false
    @Published private(set) var chineseTranslationValid = false
    @Published private(set) var chineseTranslationProblem: String?
    private var chineseTranslationToken: UUID?
    @Published private(set) var state: RunState = .idle
    @Published private(set) var job: Job = .game
    @Published private(set) var logLines: [LogLine] = []
    @Published private(set) var launchPreparation: LaunchPreparationProgress?
    /// Log window: keep scrolled to the newest line.
    @Published var followLog = true
    /// The last "STOP:" or error line, shown when the game exits with an error.
    @Published private(set) var lastProblem: String? = nil

    /// BBRepoPath from Info.plist, written by tools/macos/build_launcher.sh.
    let embeddedRepoPath: String?
    /// The release app's own game engine (Contents/Resources/bbport, tools/macos/package.sh).
    let engineURL: URL?
    /// The release's version (CFBundleShortVersionString).
    let appVersion: String

    private var process: Process?
    private var collector: OutputCollector?
    private var pollTask: Task<Void, Never>?
    private var exitSeen: Date?
    private var nextLineID = 0
    private var ini = IniFile()
    /// The repository bbport.ini, mods and patches were last read from.
    private var loadedRepo: URL?
    private var gameCheckToken: UUID?
    private var checkingGameFolder: String?
    private var checkedGameFolder: String?
    private var inputRevisions = LaunchInputRevisions()
    private let inputMonitor = LaunchInputMonitor()
    private var lastInputReport: Data?
    @Published private var pendingPlay: PendingPlay?
    private var modConfiguration: Data?
    private var discoveredModNames: [String] = []
    @Published private var modPreparationPending = false
    private lazy var modPreparation: ModPreparation = {
        let preparation = ModPreparation()
        preparation.changed = { [weak self, weak preparation] in
            guard let self, let preparation else { return }
            self.modPreparationPending = preparation.pending
            if !preparation.pending {
                Task { @MainActor [weak self] in self?.refreshPendingInputs() }
            }
        }
        return preparation
    }()
    private var initializingInputs = true
    private var readingConfiguration = false
    private var iniSaveTask: Task<Void, Never>?
    private var modProfileSave = PendingJSONConfiguration()
    private var patchProfileSave = PendingJSONConfiguration()
    private var profileSaveError: String?
    private var restoringPreferences = false
    private var forceManagedInspection = Set<LaunchInputDomain>()
    @Published private(set) var runtimeCapabilities = LauncherRuntime.legacy

    private let cacheMaintenance = CacheMaintenance()

    private var canMaintainCaches: Bool {
        usesBuiltInEngine && runtimeCapabilities.isNativeArm64 && runtimeCapabilities.automaticMetalPreparation
            && prefs.renderer == "metal" && prefs.cpuBackend == .fex
    }

    private func scheduleCacheMaintenance() {
        cacheMaintenance.schedule { [weak self] in
            guard let self, self.canMaintainCaches, self.canRequestPlay, self.pendingPlay == nil,
                  let repo = self.engineURL else { return nil }
            return (repo, self.environment())
        }
    }

    private init() {
        embeddedRepoPath = Bundle.main.object(forInfoDictionaryKey: "BBRepoPath") as? String
        let engine = Bundle.main.resourceURL.map { $0.appendingPathComponent("bbport", isDirectory: true) }
            .flatMap { FileManager.default.fileExists(atPath: $0.appendingPathComponent(".packaged").path) ? $0 : nil }
        engineURL = engine
        // The full release version (0.4-v1) from the engine; About shows only the number part.
        let release = engine.flatMap { try? String(contentsOf: $0.appendingPathComponent(".version"), encoding: .utf8) }
        appVersion = release?.trimmingCharacters(in: .whitespacesAndNewlines)
            ?? Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
        var initialPrefs = LauncherPrefs.load(from: UserDefaults.standard)
        // Import only folder locations on first use, not the old engine's performance options.
        if !UserDefaults.standard.bool(forKey: "optimizedFoldersImported") {
            let legacy = UserDefaults.standard.persistentDomain(forName: "io.github.bbport.mac") ?? [:]
            if initialPrefs.gameFolder.isEmpty { initialPrefs.gameFolder = legacy["gameFolder"] as? String ?? "" }
            if initialPrefs.userFolder.isEmpty { initialPrefs.userFolder = legacy["userFolder"] as? String ?? "" }
            initialPrefs.save(to: UserDefaults.standard)
            UserDefaults.standard.set(true, forKey: "optimizedFoldersImported")
        }
        prefs = initialPrefs
        loadedRepo = repoURL
        reloadIni()
        configureInputMonitor()
        initializingInputs = false
        scheduleCacheMaintenance()
        refreshChecks(forceManaged: false)
        synchronizeOfflineRestore()
        let store = saveStore, online = prefs.online
        let legacy = dataURL.appendingPathComponent("online-user")
        runSaveOperation({ try store.prepareMode(online: online, legacy: legacy) }, then: { [weak self] in
            if self?.prefs.cloudSaves == true { self?.synchronizeCloudSaves() }
        })
    }

    // MARK: - Paths

    /// The release app runs its built-in engine unless Settings name a checkout.
    var usesBuiltInEngine: Bool { engineURL != nil && prefs.repoOverride.isEmpty }

    /// Settings override, else the release app's engine, else the path embedded at build time,
    /// else a repository above the app.
    var repoURL: URL? {
        if !prefs.repoOverride.isEmpty {
            return URL(fileURLWithPath: (prefs.repoOverride as NSString).expandingTildeInPath, isDirectory: true)
        }
        if let engineURL { return engineURL }
        if let embeddedRepoPath, !embeddedRepoPath.isEmpty {
            let url = URL(fileURLWithPath: embeddedRepoPath, isDirectory: true)
            if isRepository(url) { return url }
        }
        return findRepository(above: Bundle.main.bundleURL) ?? embeddedRepoPath.map { URL(fileURLWithPath: $0, isDirectory: true) }
    }

    /// Separate settings/cache for the optimized app; the saves folder remains shared.
    var dataURL: URL { Self.applicationSupportURL.appendingPathComponent("optimized-launcher", isDirectory: true) }

    var keyboardMap: KeyboardMap { KeyboardMap(ini: ini.values, prefs: prefs) }

    var profile: OptimizedProfile { OptimizedProfile(prefs: prefs, game: game, runtime: runtimeCapabilities) }

    static var applicationSupportURL: URL {
        if let root = qaApplicationSupportURL(
            bundleIdentifier: Bundle.main.bundleIdentifier,
            previewPath: Bundle.main.object(forInfoDictionaryKey: "BBPreviewDataPath") as? String) {
            return root
        }
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
        return base.appendingPathComponent("bbport", isDirectory: true)
    }

    /// Nothing is written outside a real checkout (a mistyped override, no embedded path) or the
    /// release app's data folder.
    private var hasRepository: Bool { usesBuiltInEngine || (repoURL.map(isRepository) ?? false) }

    var iniURL: URL { dataURL.appendingPathComponent("bbport.ini") }
    var lastRunLogURL: URL { dataURL.appendingPathComponent("out/last-run.log") }

    var userFolderURL: URL {
        prefs.userFolder.isEmpty ? Self.applicationSupportURL.appendingPathComponent("user", isDirectory: true)
            : URL(fileURLWithPath: (prefs.userFolder as NSString).expandingTildeInPath, isDirectory: true)
    }
    var modsFolderURL: URL { folder(prefs.modsFolder, default: "mods") }
    var patchesFolderURL: URL { folder(prefs.patchesFolder, default: "patches") }
    private var modsConfigURL: URL { dataURL.appendingPathComponent("mods.json") }
    private var patchesConfigURL: URL { dataURL.appendingPathComponent("patches.json") }

    private func folder(_ custom: String, default name: String) -> URL {
        if custom.isEmpty { return dataURL.appendingPathComponent(name, isDirectory: true) }
        return URL(fileURLWithPath: (custom as NSString).expandingTildeInPath, isDirectory: true)
    }

    // MARK: - State

    var isRunning: Bool { process != nil }

    var canPlay: Bool {
        !isRunning && !saveBusy && !uiModBusy && !chineseTranslationBusy && !uiModStatus.blocksPlay
            && !inputRevisions.needsCheck(.engine) && !inputRevisions.needsCheck(.game)
            && (gameCheck.level != .ok || !inputRevisions.needsCheck(.uiMod))
            && !inputRevisions.needsCheck(.translation)
            && (!prefs.usesCommunityChinese || chineseTranslationValid)
            && repoCheck.allowsPlay && gameCheck.allowsPlay
            && runtimeCapabilities.supports(renderer: prefs.renderer)
    }


    var canRequestPlay: Bool { canPlay && pendingPlay == nil }

    var statusText: String {
        if saveBusy { return saveStatus }
        if pendingPlay != nil && modPreparationPending { return L10n.key("Preparing game…") }
        if uiModBusy { return L10n.key("Checking or updating UI files…") }
        if uiModStatus.blocksPlay { return uiModStatus.message }
        if !isRunning && prefs.usesCommunityChinese {
            if chineseTranslationBusy { return L10n.key("Checking translation files…") }
            if !chineseTranslationValid { return L10n.key("Import the matching GOTY Chinese package to play.") }
        }
        switch state {
        case .idle:
            if !repoCheck.allowsPlay { return repoCheck.message }
            if !gameCheck.allowsPlay {
                return checkingGameFolder != nil ? L10n.key("Checking game folder…") : L10n.key("Choose the game folder")
            }
            if !canRequestPlay { return L10n.key("Checking launch requirements…") }
            return L10n.key("Ready")
        case .running:
            if let progress = launchPreparation, !progress.finished {
                return L10n.key(progress.failed ? "Preparation failed" : "Preparing game…")
            }
            return job == .update ? L10n.key("Updating…") : L10n.key("Running")
        case .stopping:
            return L10n.key("Stopping…")
        case let .exited(status, bySignal):
            if bySignal { return L10n.format("Stopped (signal %@)", String(describing: status)) }
            if job == .update {
                return status == 0 ? L10n.key("Updated") : L10n.key("The update failed: see the log")
            }
            return status == 0 ? L10n.key("The game exited") : L10n.format("The game exited with code %@: see the log", String(describing: status))
        case let .failed(message):
            return L10n.format("Could not start: %@", String(describing: message))
        }
    }

    private func prefsChanged(from old: LauncherPrefs) {
        guard !restoringPreferences else { return }
        guard prefs != old else { return }
        if !initializingInputs,
           prefs.modsFolder != old.modsFolder || prefs.patchesFolder != old.patchesFolder || prefs.repoOverride != old.repoOverride {
            guard flushProfileSaves() else {
                restoringPreferences = true
                prefs = old
                restoringPreferences = false
                return
            }
        }
        prefs.save(to: UserDefaults.standard)
        // Initial INI normalization edits preferences before the event stream
        // and the initial checks are ready. Do that one initial pass below.
        guard !initializingInputs else { return }
        if prefs.renderer != old.renderer {
            normalizeRendererSettings()
        }
        if prefs.renderer != old.renderer || prefs.cpuBackend != old.cpuBackend {
            inputRevisions.changed([.engine])
            refreshPendingInputs()
        }
        if prefs.repoOverride != old.repoOverride {
            configureInputMonitor()
            refreshChecks()
            if repoURL != loadedRepo { reloadRepositoryFiles() }
            return
        }
        if prefs.gameFolder != old.gameFolder {
            uiModStatus = UIModStatus()
            inputRevisions.changed([.game, .uiMod])
        }
        if prefs.ultrawide != old.ultrawide || prefs.uiModFolder != old.uiModFolder { inputRevisions.changed([.uiMod]) }
        if prefs.modsFolder != old.modsFolder { inputRevisions.changed([.mods]) }
        if prefs.patchesFolder != old.patchesFolder { inputRevisions.changed([.patches]) }
        if prefs.language != old.language || prefs.communityChinese != old.communityChinese
            || prefs.chineseSimplifiedFolder != old.chineseSimplifiedFolder
            || prefs.chineseTraditionalFolder != old.chineseTraditionalFolder {
            inputRevisions.changed([.translation])
        }
        if prefs.gameFolder != old.gameFolder || prefs.uiModFolder != old.uiModFolder
            || prefs.modsFolder != old.modsFolder || prefs.patchesFolder != old.patchesFolder
            || prefs.chineseTranslationFolder != old.chineseTranslationFolder { configureInputMonitor() }
        refreshPendingInputs()
    }

    /// bbport.ini and the mod and patch lists of the current repository.
    private func reloadRepositoryFiles() {
        loadedRepo = repoURL
        reloadIni()
    }

    /// Explicit user check / upgrade boundary. Ordinary activation only drains events.
    func refreshChecks(forceManaged: Bool = true) {
        if forceManaged { forceManagedInspection.formUnion([.uiMod, .translation]) }
        inputRevisions.changed(Set(LaunchInputDomain.allCases))
        refreshPendingInputs()
    }

    private func managedConfirmation(repo: URL, python: String) -> ManagedInputConfirmation {
        ManagedInputConfirmation(directory: dataURL.appendingPathComponent("input-confirmations"), python: python,
            journalTool: repo.appendingPathComponent("native-runtime-tools/startup_change_journal.py"))
    }

    private func managedBinding(repo: URL, helper: String, values: [String: String]) -> [String: String]? {
        guard let data = try? Data(contentsOf: repo.appendingPathComponent("SOURCE-PARITY.json")), data.count <= 1024 * 1024,
              let document = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              let files = document["effective_sources"] as? [String: String],
              let identity = files[helper], identity.count == 64 else { return nil }
        return values.merging(["helper": identity, "protocol": "managed-assets-v1"]) { _, rhs in rhs }
    }

    private func configureInputMonitor() {
        func url(_ path: String) -> URL { URL(fileURLWithPath: (path as NSString).expandingTildeInPath) }
        var routes: [LaunchInputDomain: [URL]] = [
            .mods: [modsFolderURL], .patches: [patchesFolderURL, patchesConfigURL],
            .modSelection: [modsConfigURL],
            .uiMod: [dataURL.appendingPathComponent("ui-mod-backups")]
        ]
        if !prefs.gameFolder.isEmpty {
            let game = url(prefs.gameFolder)
            routes[.mods, default: []].append(url(prefs.gameFolder + "-mods"))
            routes[.game] = [game.appendingPathComponent("eboot.bin"), game.appendingPathComponent("sce_sys/param.sfo")]
            routes[.uiMod, default: []].append(game.appendingPathComponent("dvdroot_ps4/menu"))
        }
        if !prefs.uiModFolder.isEmpty { routes[.uiMod, default: []].append(url(prefs.uiModFolder)) }
        if !prefs.chineseTranslationFolder.isEmpty { routes[.translation] = [url(prefs.chineseTranslationFolder)] }
        if let repo = repoURL {
            routes[.engine] = [".packaged", "NATIVE-METAL.json", "BBCPU-COMPONENT.json", "GAME-PSO-COMPONENT.json",
                "ARM64-LOCAL-PREPARATION.json", "tools/macos", "bin", "python/bin/python3", "deps-arm64", "out/native-05-checkout"].map { repo.appendingPathComponent($0) }
            routes[.uiMod, default: []].append(repo.appendingPathComponent("scripts/ultrawide_ui.py"))
            routes[.translation, default: []].append(repo.appendingPathComponent("scripts/chinese_translation.py"))
            routes[.patches, default: []].append(repo.appendingPathComponent("patches/Bloodborne.xml"))
        }
        // Consume events from the previous selection before replacing its stream.
        inputRevisions.changed(inputMonitor.takeChanges(flush: true))
        inputMonitor.start(routes: routes) { [weak self] in
            Task { @MainActor [weak self] in self?.refreshChangedInputs() }
        }
    }

    func refreshChangedInputs(recheckWithoutMonitor: Bool = true) {
        var changed = inputMonitor.takeChanges(flush: true)
        if changed.contains(.game) { changed.insert(.uiMod) }
        inputRevisions.changed(changed)
        // An unavailable event service is unknown state, never a reuse proof.
        if recheckWithoutMonitor && !inputMonitor.isAvailable {
            inputRevisions.changed(Set(LaunchInputDomain.allCases))
        }
        refreshPendingInputs()
    }

    private func recordInputChecks(_ boundary: String) {
        let report: [String: Any] = ["schema": 1, "boundary": boundary,
            "event_service_available": inputMonitor.isAvailable, "domains": inputRevisions.report]
        guard let data = try? JSONSerialization.data(withJSONObject: report, options: [.sortedKeys]) else { return }
        guard data != lastInputReport else { return }
        let path = dataURL.appendingPathComponent("out/launch-input-checks.json")
        try? FileManager.default.createDirectory(at: path.deletingLastPathComponent(), withIntermediateDirectories: true)
        do { try data.write(to: path, options: .atomic); lastInputReport = data } catch { }
    }

    private func refreshPendingInputs() {
        guard !isRunning else { return }
        if inputRevisions.needsCheck(.engine) {
            let revision = inputRevisions.begin(.engine)
            runtimeCapabilities = LauncherRuntime.load(from: repoURL)
            repoCheck = checkOptimizedEngine(repoURL, packaged: usesBuiltInEngine, renderer: prefs.renderer, cpuBackend: prefs.cpuBackend, capabilities: runtimeCapabilities)
            inputRevisions.complete(.engine, revision: revision)
        }
        if inputRevisions.needsCheck(.game) { refreshGameCheck() }
        if inputRevisions.needsCheck(.translation) { refreshChineseTranslation() }
        if inputRevisions.needsCheck(.uiMod), !inputRevisions.needsCheck(.game) { refreshUIMod() }
        if inputRevisions.needsCheck(.mods) { refreshMods() }
        else if inputRevisions.needsCheck(.modSelection) { refreshMods(rediscover: false) }
        if inputRevisions.needsCheck(.patches) { refreshPatches() }
        scheduleModPreparation()
        recordInputChecks("state-update")
        switch pendingPlay?.next(canPlay: canPlay, checkingInputs: checkingPlayInputs,
                                 preparingMods: modPreparationPending, saving: saveBusy) {
        case .flushModPreparation:
            modPreparation.flush()
        case .prepareSaves:
            pendingPlay = nil
            startGame()
        case .launch(let saves):
            pendingPlay = nil
            startPreparedGame(saves, resumingInputChecks: true)
        case .cancel:
            pendingPlay = nil
        case .wait, nil:
            break
        }
    }

    func invalidatePendingPlaySaves() {
        pendingPlay = pendingPlay?.savesNeedPreparation
    }

    func resumePendingPlayAfterSave(succeeded: Bool) {
        guard pendingPlay != nil, !saveBusy else { return }
        if succeeded { refreshPendingInputs() }
        else { pendingPlay = nil }
    }

    private var checkingPlayInputs: Bool {
        checkingGameFolder != nil || uiModBusy || chineseTranslationBusy
    }

    func chooseChineseTranslation() {
        guard !isRunning, !chineseTranslationBusy, prefs.isChinese else { return }
        let panel = NSOpenPanel()
        panel.message = L10n.key("Choose the GOTY zh-cn / zh-tw ZIP or extracted folder")
        panel.prompt = L10n.key("Import")
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        refreshChineseTranslation(importing: url.path)
    }

    private func refreshChineseTranslation(importing source: String? = nil) {
        guard !isRunning else { return }
        guard !chineseTranslationBusy else { return }
        if source != nil { inputRevisions.changed([.translation]) }
        let revision = inputRevisions.begin(.translation)
        let token = UUID()
        chineseTranslationToken = token
        chineseTranslationValid = false
        chineseTranslationProblem = nil
        guard prefs.usesCommunityChinese || source != nil else {
            inputRevisions.complete(.translation, revision: revision); return
        }
        let language = prefs.language
        let folder = source ?? prefs.chineseTranslationFolder
        guard !folder.isEmpty, let repo = repoURL else {
            inputRevisions.complete(.translation, revision: revision); return
        }
        let bundled = repo.appendingPathComponent("python/bin/python3").path
        guard let python = FileManager.default.isExecutableFile(atPath: bundled) ? bundled : findPython() else {
            inputRevisions.complete(.translation, revision: revision); return
        }
        let helper = ChineseTranslationHelper(repo: repo, python: python, data: dataURL)
        let confirmation = managedConfirmation(repo: repo, python: python)
        let binding = managedBinding(repo: repo, helper: "scripts/chinese_translation.py", values: ["language": language, "folder": folder])
        let reuse = source == nil && forceManagedInspection.remove(.translation) == nil
        chineseTranslationBusy = true
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let result = Result {
                try confirmation.inspect(name: "translation", binding: source == nil ? binding : nil,
                    roots: [URL(fileURLWithPath: folder)], allowReuse: reuse) {
                    try helper.run(source == nil ? "inspect" : "import", folder: folder, language: language)
                }
            }
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.inputRevisions.finished(.translation, revision: revision)
                guard self.chineseTranslationToken == token else { return }
                if case .success(let confirmed) = result {
                    self.inputRevisions.managed(.translation, reused: confirmed.reused, journalSeconds: confirmed.journalSeconds)
                }
                // A source, script or repository change invalidates an outstanding inspection.
                guard self.repoURL == repo, self.prefs.language == language,
                      source != nil || self.prefs.chineseTranslationFolder == folder else {
                    self.chineseTranslationBusy = false
                    self.refreshChineseTranslation()
                    return
                }
                if source == nil && self.inputRevisions.revision(.translation) != revision {
                    self.chineseTranslationBusy = false; self.refreshPendingInputs(); return
                }
                switch result {
                case .success(let confirmed):
                    let report = confirmed.value
                    if source != nil {
                        if language == "10" { self.prefs.chineseTraditionalFolder = report.folder }
                        else { self.prefs.chineseSimplifiedFolder = report.folder }
                    }
                    self.chineseTranslationValid = self.prefs.usesCommunityChinese && report.valid
                case .failure(let error):
                    self.chineseTranslationProblem = error.localizedDescription
                }
                // Saving a newly managed destination may dirty the selection.
                // Only the captured revision is confirmed; pending events or
                // a changed destination receive their own current inspection.
                self.chineseTranslationBusy = false
                self.inputRevisions.complete(.translation, revision: revision)
                self.refreshPendingInputs()
            }
        }
    }

    private func refreshGameCheck() {
        let path = prefs.gameFolder
        guard checkingGameFolder != path else { return }
        let revision = inputRevisions.begin(.game)
        let token = UUID()
        gameCheckToken = token
        checkingGameFolder = path
        if checkedGameFolder != path {
            gameCheck = Check(level: .error, message: L10n.key("Checking game folder…"))
        }
        // A sleeping external/network drive can block even a tiny metadata read. Never
        // hold the interface thread, and discard results if the user chooses another folder.
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let check = checkGameFolder(path)
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.inputRevisions.finished(.game, revision: revision)
                guard self.gameCheckToken == token, self.prefs.gameFolder == path else { return }
                self.checkingGameFolder = nil
                guard self.inputRevisions.complete(.game, revision: revision) else {
                    self.refreshPendingInputs(); return
                }
                self.checkedGameFolder = path
                self.gameCheck = check
                self.refreshPendingInputs()
            }
        }
    }

    func reloadIni() {
        let wasReading = readingConfiguration; readingConfiguration = true
        defer { readingConfiguration = wasReading }
        ini = IniFile.load(iniURL)
        game = GameSettings(ini: ini.values)
        normalizeRendererSettings()
    }

    func normalizeRendererSettings() {
        if prefs.renderer == "metal" {
            prefs.presentMode = profile.presentMode
            if !["off", "metalfx"].contains(game.upscaler) { game.upscaler = "metalfx" }
            game.objectMotion = false
            game.sharpen = false
        } else if game.upscaler == "metalfx" {
            game.upscaler = "fsr3"
        }
    }

    private func saveIni() throws {
        guard hasRepository else { return }
        ini = IniFile.load(iniURL)  // the in-game menu may have rewritten it
        var edits = profile.settings.iniValues
        if ini.values["pad.r1"] == nil {
            edits.append((key: "pad.r1", value: "rightshoulder,paddle3,paddle4"))
        }
        let text = ini.text(applying: edits)
        try ConfigurationFiles.writeIfChanged(Data(text.utf8), to: iniURL)
        ini = IniFile.load(iniURL)
    }

    private var maySaveEditedConfiguration: Bool {
        !initializingInputs && !readingConfiguration && !isRunning && hasRepository
    }

    private func scheduleIniSave() {
        guard maySaveEditedConfiguration else { return }
        iniSaveTask?.cancel()
        iniSaveTask = Task { [weak self] in
            do { try await Task.sleep(nanoseconds: 150_000_000) } catch { return }
            guard let self, self.maySaveEditedConfiguration else { return }
            try? self.saveIni()
            self.iniSaveTask = nil
        }
    }

    private func flushIniSave() throws {
        iniSaveTask?.cancel(); iniSaveTask = nil
        try saveIni()
    }

    // MARK: - Folders

    func chooseGameFolder() {
        if let path = chooseFolder(message: L10n.key("Choose the game folder (with eboot.bin)"), startingAt: prefs.gameFolder) {
            if prefs.gameFolder == path {
                inputRevisions.changed([.game, .uiMod]); refreshPendingInputs(); return
            }
            prefs.gameFolder = path
        }
    }

    // Choosing a valid folder enables its UI fix. Turning Ultrawide off
    // restores a managed install; changing between wide aspect ratios never restricts it.
    func chooseUIModFolder() {
        guard !isRunning, !uiModBusy else { return }
        if let path = chooseFolder(message: L10n.key("Choose the extracted UI fix folder to back up and install its .gfx files"),
                                   startingAt: prefs.uiModFolder) {
            requestUIMod("enable", candidate: path)
        }
    }

    func setUIModEnabled(_ enabled: Bool) {
        requestUIMod(enabled ? "enable" : "disable")
    }

    private func refreshUIMod() { requestUIMod("inspect") }

    private func requestUIMod(_ action: String, candidate: String? = nil) {
        guard !isRunning, !uiModBusy, gameCheck.level == .ok, let repo = repoURL else { return }
        if action != "inspect" { inputRevisions.changed([.uiMod]) }
        let revision = inputRevisions.begin(.uiMod)
        let bundled = repo.appendingPathComponent("python/bin/python3").path
        guard let python = FileManager.default.isExecutableFile(atPath: bundled) ? bundled : findPython() else { return }
        let helper = UIModHelper(repo: repo, python: python, data: dataURL)
        let gamePath = prefs.gameFolder
        let selected = candidate ?? prefs.uiModFolder
        let wide = prefs.ultrawide
        let confirmation = managedConfirmation(repo: repo, python: python)
        let binding = managedBinding(repo: repo, helper: "scripts/ultrawide_ui.py",
            values: ["game": gamePath, "folder": selected, "wide": String(wide)])
        let gameURL = URL(fileURLWithPath: (gamePath as NSString).expandingTildeInPath)
        let gameIdentity = ManagedInputConfirmation.digest(Data(LaunchInputMonitor.physicalPath(gameURL).utf8))
        let backup = dataURL.appendingPathComponent("ui-mod-backups/" + gameIdentity)
        // This is the launcher's own optional state directory, not a game
        // asset. Give an empty install a stable, quiet journal root rather
        // than watching every log/cache write in the data parent.
        if !FileManager.default.fileExists(atPath: backup.path), LaunchInputMonitor.physicalPath(backup) == backup.path {
            try? FileManager.default.createDirectory(at: backup, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
        var roots = [gameURL.appendingPathComponent("dvdroot_ps4/menu"), backup]
        if !selected.isEmpty { roots.append(URL(fileURLWithPath: (selected as NSString).expandingTildeInPath)) }
        let watchedRoots = roots
        let reuse = action == "inspect" && forceManagedInspection.remove(.uiMod) == nil
        uiModBusy = true
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var report = UIModStatus()
            var problem: String?
            var work: ManagedInputConfirmation.Result<UIModStatus>?
            do {
                let confirmed = try confirmation.inspect(name: "ui-mod", binding: action == "inspect" ? binding : nil,
                    roots: watchedRoots, allowReuse: reuse) {
                    var current = try helper.run(action, game: gamePath, folder: selected)
                    if !wide && (current.enabled || current.needsRecovery) {
                        current = try helper.run("disable", game: gamePath, folder: selected)
                    }
                    return current
                }
                work = confirmed; report = confirmed.value
                if candidate != nil && !report.folderValid { problem = report.message }
            } catch {
                problem = error.localizedDescription
                report = (try? helper.run("inspect", game: gamePath, folder: selected))
                    ?? UIModStatus(blocksPlay: true, message: error.localizedDescription)
            }
            if !wide && (report.enabled || report.needsRecovery) { report.blocksPlay = true }
            DispatchQueue.main.async { [weak self] in
                guard let self else { return }
                self.inputRevisions.finished(.uiMod, revision: revision)
                if let work { self.inputRevisions.managed(.uiMod, reused: work.reused, journalSeconds: work.journalSeconds) }
                guard self.prefs.gameFolder == gamePath, self.repoURL == repo,
                      self.prefs.ultrawide == wide,
                      candidate != nil || self.prefs.uiModFolder == selected else {
                    self.uiModBusy = false
                    self.refreshPendingInputs()
                    return
                }
                // Keep the successful management action's chosen source even
                // if its writes generated events. Inspect that CURRENT source
                // next; never lose the new selection or confirm a newer epoch.
                if problem == nil, let candidate, report.folderValid { self.prefs.uiModFolder = candidate }
                guard self.inputRevisions.revision(.uiMod) == revision else {
                    self.uiModBusy = false; self.refreshPendingInputs(); return
                }
                self.uiModStatus = report
                if let problem {
                    self.uiModStatus.message = problem
                    self.uiModStatus.folderValid = false
                    self.uiModStatus.canEnable = false
                }
                self.uiModBusy = false
                self.inputRevisions.complete(.uiMod, revision: revision)
                self.refreshPendingInputs()
            }
        }
    }

    func chooseUserFolder() {
        if let path = chooseFolder(message: L10n.key("Choose the saves folder"), startingAt: userFolderURL.path) {
            prefs.userFolder = path
        }
    }

    func chooseModsFolder() {
        guard flushProfileSaves() else { return }
        if let path = chooseFolder(message: L10n.key("Choose the mods folder"), startingAt: modsFolderURL.path) {
            prefs.modsFolder = path
        }
    }

    func choosePatchesFolder() {
        guard flushProfileSaves() else { return }
        if let path = chooseFolder(message: L10n.key("Choose the patches folder"), startingAt: patchesFolderURL.path) {
            prefs.patchesFolder = path
        }
    }

    func chooseRepository() {
        guard flushProfileSaves() else { return }
        if let path = chooseFolder(message: L10n.key("Choose the bbport repository (with tools/macos/run.sh)"),
                                   startingAt: repoURL?.path) {
            prefs.repoOverride = path
        }
    }

    private func chooseFolder(message: String, startingAt path: String?) -> String? {
        let panel = NSOpenPanel()
        panel.message = message
        panel.prompt = L10n.key("Choose")
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        if let path, !path.isEmpty {
            panel.directoryURL = URL(fileURLWithPath: (path as NSString).expandingTildeInPath, isDirectory: true)
        }
        guard panel.runModal() == .OK, let url = panel.url else { return nil }
        return url.path
    }

    /// Opens a folder in Finder, creating it first so that a new saves or mods folder opens.
    func reveal(_ url: URL) {
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        NSWorkspace.shared.open(url)
    }

    // MARK: - Mods (mods.json: {"order": [...], "disabled": [...]})

    func refreshMods(rediscover: Bool = true) {
        // A filesystem notification may refer to the failed save itself or to
        // an outside writer. Neither may replace a still-unsaved UI selection.
        guard !modProfileSave.isPending else { return }
        let wasReading = readingConfiguration; readingConfiguration = true
        defer { readingConfiguration = wasReading }
        let revision = rediscover ? inputRevisions.begin(.mods) : nil
        let selectionRevision = inputRevisions.begin(.modSelection)
        let profile = readJSON(modsConfigURL)
        modConfiguration = try? Data(contentsOf: modsConfigURL)
        let order = profile["order"] as? [String] ?? []
        let disabled = profile["disabled"] as? [String] ?? []
        if rediscover { discoveredModNames = discoverMods(in: modsFolderURL) }
        // Saved order first; new folders are appended alphabetically (mods.py selected()).
        mods = ModSelection.entries(available: discoveredModNames, order: order, disabled: disabled)
            .map { ModEntry(name: $0.name, isOn: $0.isOn) }
        // Normalize only at the initial/current selection event. Ordinary Play
        // no longer re-reads and serializes an already-saved selection.
        saveModProfile()
        if let revision { inputRevisions.complete(.mods, revision: revision) }
        inputRevisions.complete(.modSelection, revision: selectionRevision)
    }

    func moveMod(_ id: ModEntry.ID, by offset: Int) {
        guard let index = mods.firstIndex(where: { $0.id == id }) else { return }
        let target = index + offset
        guard mods.indices.contains(target) else { return }
        mods.swapAt(index, target)
    }

    func saveModProfile() {
        guard hasRepository else { return }
        do {
            try modProfileSave.save(["order": mods.map(\.name), "disabled": mods.filter { !$0.isOn }.map(\.name)], to: modsConfigURL)
            modConfiguration = try? Data(contentsOf: modsConfigURL)
            clearRecoveredProfileSaveError()
        } catch { profileSaveFailed(error) }
    }

    private func scheduleModPreparation() {
        guard !initializingInputs, !readingConfiguration, !isRunning else { return }
        let request: ModPreparationRequest?
        if runtimeCapabilities.automaticMetalPreparation, canPlay, !modProfileSave.isPending,
           !inputRevisions.needsCheck(.mods), !inputRevisions.needsCheck(.modSelection), let repo = repoURL {
            request = ModPreparationRequest.make(repository: repo, environment: environment(), configuration: modConfiguration,
                sourceRevisions: [LaunchInputDomain.mods, .game, .uiMod, .translation].map { inputRevisions.revision($0) })
        } else { request = nil }
        modPreparation.update(request)
    }

    // MARK: - Third-party patches (patches.json: the switches that differ from isEnabled)

    func refreshPatches() {
        guard !patchProfileSave.isPending else { return }
        let wasReading = readingConfiguration; readingConfiguration = true
        defer { readingConfiguration = wasReading }
        let revision = inputRevisions.begin(.patches)
        let profile = readJSON(patchesConfigURL)
        let enabled = Set(profile["enabled"] as? [String] ?? [])
        let disabled = Set(profile["disabled"] as? [String] ?? [])
        let builtIn = (repoURL ?? dataURL).appendingPathComponent("patches/Bloodborne.xml")
        patches = discoverPatches(in: patchesFolderURL, builtIn: builtIn).map { meta in
            var subtitle = String(meta.key.split(separator: "/", maxSplits: 1).first ?? "")
            if let author = meta.author { subtitle += " · Author: \(author)" }
            let isOn = enabled.contains(meta.key) || (meta.enabledByDefault && !disabled.contains(meta.key))
            return PatchEntry(key: meta.key, title: meta.name, subtitle: subtitle, note: meta.note,
                              enabledByDefault: meta.enabledByDefault, isOn: meta.name.hasPrefix("Resolution Patch ") ? false : isOn)
        }
        // Preserve mandatory first-use/default normalization (including the
        // disabled Resolution Patch rows), without repeating it at Play.
        savePatchProfile()
        inputRevisions.complete(.patches, revision: revision)
    }

    func savePatchProfile() {
        guard hasRepository else { return }
        let profile = readJSON(patchesConfigURL)
        let shown = Set(patches.map(\.key))
        // Patches of files not listed now (another folder) keep their choice.
        var enabled = Set((profile["enabled"] as? [String] ?? []).filter { !shown.contains($0) })
        var disabled = Set((profile["disabled"] as? [String] ?? []).filter { !shown.contains($0) })
        for patch in patches where patch.isOn != patch.enabledByDefault {
            if patch.isOn { enabled.insert(patch.key) } else { disabled.insert(patch.key) }
        }
        do {
            try patchProfileSave.save(["enabled": enabled.sorted(), "disabled": disabled.sorted()], to: patchesConfigURL)
            clearRecoveredProfileSaveError()
        } catch { profileSaveFailed(error) }
    }

    private func readJSON(_ url: URL) -> [String: Any] {
        guard let data = try? Data(contentsOf: url),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return [:] }
        return object
    }

    private func profileSaveFailed(_ error: Error) {
        let failure = error as? PendingJSONConfiguration.Failure
        let message = L10n.format("cannot write %@: %@", failure?.url.path ?? "", error.localizedDescription)
        profileSaveError = message
        state = .failed(message)
        pendingPlay = nil
    }

    private func clearRecoveredProfileSaveError() {
        guard let message = profileSaveError, !modProfileSave.isPending, !patchProfileSave.isPending else { return }
        profileSaveError = nil
        if state == .failed(message) { state = .idle }
    }

    /// Retry the captured edits, not a selection reconstructed from stale disk
    /// data. Play and path changes proceed only after every pending save works.
    @discardableResult
    private func flushProfileSaves() -> Bool {
        do {
            let hadModSave = modProfileSave.isPending
            try modProfileSave.flush()
            if hadModSave { modConfiguration = try? Data(contentsOf: modsConfigURL) }
            try patchProfileSave.flush()
            clearRecoveredProfileSaveError()
            return true
        } catch {
            profileSaveFailed(error)
            return false
        }
    }

    // MARK: - Environment for tools/macos/run.sh

    /// Every variable the launcher controls is set explicitly (or removed), so the result does
    /// not depend on run.sh's defaults or on the environment the app was opened from.
    func environment() -> [String: String] {
        var env = OptimizedProfile.cleanEnvironment(ProcessInfo.processInfo.environment)
        let p = prefs
        for item in p.extraEnv.split(whereSeparator: { $0 == " " || $0 == "\t" || $0 == "\n" }) {
            guard let eq = item.firstIndex(of: "="), eq != item.startIndex else { continue }
            env[String(item[..<eq])] = String(item[item.index(after: eq)...])
        }
        // Source checkouts can use an installed Python; releases carry their own runtime.
        let path = env["PATH"].flatMap { $0.isEmpty ? nil : $0 } ?? "/usr/bin:/bin:/usr/sbin:/sbin"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + path
        env["PYTHONUNBUFFERED"] = "1"
        if usesBuiltInEngine, let engineURL {
            env["PYTHON"] = engineURL.appendingPathComponent("python/bin/python3").path
            env["PYTHONHOME"] = engineURL.appendingPathComponent("python").path
            env["PYTHONNOUSERSITE"] = "1"
            env.removeValue(forKey: "PYTHONPATH")
        } else if env["PYTHON"] == nil, let python = findPython() { env["PYTHON"] = python }
        // run.sh derives these from bbport.ini (output_res, live_resolution).
        for key in ["BB_RENDER_RES", "BB_OUTPUT_RES", "BB_AUTO_RENDER_RES"] {
            env.removeValue(forKey: key)
        }
        env["BB_CONFIG"] = iniURL.path
        env["BB_DATA_DIR"] = dataURL.path
        env["BB_GAME_DIR"] = (p.gameFolder as NSString).expandingTildeInPath
        env["BB_USER_DIR"] = userFolderURL.path
        env["BB_MODS_DIR"] = modsFolderURL.path
        env["BB_MODS_CONFIG"] = modsConfigURL.path
        env["BB_MODS_ENABLED"] = p.modsEnabled ? "1" : "0"
        env["BB_PATCHES_DIR"] = patchesFolderURL.path
        env["BB_PATCHES_CONFIG"] = patchesConfigURL.path
        env["BB_LANGUAGE"] = profile.environment["BB_LANGUAGE"]
        env["BB_FULLSCREEN"] = p.fullscreen ? "1" : "0"
        env["BB_GAME_MENU"] = p.gameMenu ? "1" : "0"
        env["BB_SKIP_NETWORK_CHOICE"] = p.skipNetworkChoice ? "1" : "0"
        if p.display.isEmpty { env.removeValue(forKey: "BB_DISPLAY") } else { env["BB_DISPLAY"] = p.display }
        env["BB_PRESENT_MODE"] = profile.presentMode
        env["BB_HDR"] = p.hdr && p.renderer != "metal" ? "1" : "0"
        env["BB_FPS"] = p.fpsMode
        // The ini's upscaler is overridden by BB_UPSCALER at start; both carry the same value.
        env["BB_UPSCALER"] = game.upscaler
        let limit = min(max(p.fpsLimit, 0), 480)
        if limit > 0 { env["BB_FPS_LIMIT"] = String(limit) } else { env.removeValue(forKey: "BB_FPS_LIMIT") }
        if p.drawPipe.isEmpty { env.removeValue(forKey: "BB_DRAW_PIPE") } else { env["BB_DRAW_PIPE"] = p.drawPipe }
        if p.readbacks.isEmpty { env.removeValue(forKey: "BB_READBACKS") } else { env["BB_READBACKS"] = p.readbacks }
        if p.preupload.isEmpty { env.removeValue(forKey: "BB_PREUPLOAD") } else { env["BB_PREUPLOAD"] = p.preupload }
        // Set only when on: parts of the port test these for presence, not value ("0" is on).
        for (key, on) in [("BB_NATIVE_GPU", p.nativeGpu),
                          ("BB_FRAME_STATS", p.frameStats),
                          ("BB_VK_VALIDATION", p.vkValidation)] {
            if on { env[key] = "1" } else { env.removeValue(forKey: key) }
        }
        // Do not allow diagnostics to capture controller input or trigger a restore at launch.
        for key in ["BB_PAD_FILE", "BB_PAD_REPLAY", "BB_PAD_RECORD", "BB_PRESET_FILE", "BB_TOGGLE_FILE",
                    "BB_CAPTURE_TRIGGER", "BB_PRESENT_DUMP_TRIGGER", "BB_TIMEOUT", "BB_QUICKLOAD_PENDING",
                    "BB_RENDER_RES", "BB_OUTPUT_RES", "BB_UI_RES", "BB_AUTO_RENDER_RES", "BB_DMEM_MB",
                    "BB_NATIVE_CHECKOUT", "BB_PROBE", "BB_GPU_PROCESS", "BB_GPU_DEPS"] {
            env.removeValue(forKey: key)
        }
        return profile.applyingEnvironment(to: env)
    }

    // MARK: - Running the game

    func play() {
        guard canRequestPlay else { return }
        cacheMaintenance.yieldForPlay { [weak self] in self?.beginPlay() }
    }

    private func beginPlay() {
        guard canRequestPlay else { return }
        guard flushProfileSaves() else { return }
        pendingPlay = .inputs
        refreshChangedInputs()
        recordInputChecks("play")
    }

    private func startGame() {
        guard !isRunning, !saveBusy else { return }
        if (runtimeCapabilities.isNativeArm64 || prefs.cpuBackend == .bbcpu) && !runtimeCapabilities.cpuBackends.contains(prefs.cpuBackend) {
            state = .failed(L10n.key("The selected CPU backend is not included in this build.")); return
        }
        if prefs.cloudSaves && !cloudSyncTimedOut {
            synchronizeCloudSaves(selectionChanged: { [weak self] in self?.startGame() }) { [weak self] in
                self?.prepareGameSaves()
            }
        } else { prepareGameSaves() }
    }

    private func prepareGameSaves() {
        guard !isRunning, !saveBusy else { return }
        synchronizeOfflineRestore()
        let store = saveStore
        let saves = PreparedGameSaves(user: store.user, online: prefs.online)
        let legacy = dataURL.appendingPathComponent("online-user")
        runSaveOperation({ try store.prepareMode(online: saves.online, legacy: legacy, newSession: true) },
                         selectionChanged: { [weak self] in self?.startGame() }) { [weak self] in
            self?.startPreparedGame(saves)
        }
    }

    private func startPreparedGame(_ saves: PreparedGameSaves, resumingInputChecks: Bool = false) {
        guard process == nil else { return }
        guard flushProfileSaves() else { return }
        // Save preparation is asynchronous. Consume events that arrived in
        // that interval before committing the original game launch. On resume,
        // drain real events without restarting the fallback checks just completed.
        refreshChangedInputs(recheckWithoutMonitor: !resumingInputChecks)
        // Refresh may normalize a newly discovered selection and fail its save.
        guard !modProfileSave.isPending, !patchProfileSave.isPending else { return }
        guard canPlay, let repo = repoURL else {
            if checkingPlayInputs { pendingPlay = .prepared(saves) }
            return
        }
        if modPreparationPending {
            pendingPlay = .prepared(saves); modPreparation.flush(); return
        }
        if saves != PreparedGameSaves(user: userFolderURL, online: prefs.online) {
            startGame()
            return
        }
        let qaID = Bundle.main.bundleIdentifier ?? ""
        let isolatedQA = qaID.range(of: #"^io\.github\.bbport\.optimized\.options-qa\.arm64\.gui\.[0-9]+$"#, options: .regularExpression) != nil
        var env = runtimeCapabilities.launchEnvironment(environment(), isolatedQA: isolatedQA, cpuBackend: prefs.cpuBackend, compileJobs: prefs.cpuCompileJobs)
        if canMaintainCaches { env["BB_ARM_IDLE_MAINTENANCE"] = "1" }
        if prefs.online {
            guard profile.onlineActive else {
                state = .failed(L10n.key("Online play currently requires the Metal backend.")); return
            }
            onlineController.load()
            guard let account = onlineController.account else {
                state = .failed(L10n.key("Sign in on the Online page before playing online.")); return
            }
            env.merge(HuntersDream.environment) { _, value in value }
            env["BB_NET_BACKEND"] = "thd"
            env["BB_THD_ONLINE_ID"] = account.name
            env["BB_THD_TOKEN"] = account.token
            env["BB_THD_VERIFY_TLS"] = "1"
            env["BB_COMMUNITY_SERVER"] = HuntersDream.game.absoluteString
            env["BB_CLIENT_VERSION"] = "BloodEchoes/\(appVersion)"
        }
        do {
            try flushIniSave()
        } catch {
            state = .failed(L10n.format("cannot write %@: %@", String(describing: iniURL.path), String(describing: error.localizedDescription)))
            return
        }
        let summary = ["BB_GAME_DIR", "BB_LANGUAGE", "BB_FPS", "BB_UPSCALER", "BB_FULLSCREEN", "BB_PRESENT_MODE"]
            .map { "\($0)=\(env[$0] ?? "")" }.joined(separator: " ")
        start(.game, arguments: ["tools/macos/run_optimized.sh"], in: repo, env: env,
              echo: "$ \(summary) bash tools/macos/run_optimized.sh")
    }

    private func start(_ job: Job, arguments: [String], in repo: URL, env: [String: String], echo: String) {
        logLines = []
        lastProblem = nil
        exitSeen = nil
        self.job = job
        launchPreparation = job == .game && runtimeCapabilities.automaticMetalPreparation
            ? LaunchPreparationProgress() : nil
        // ~/… rather than the full path: logs get pasted into reports.
        appendLines(["$ cd \((repo.path as NSString).abbreviatingWithTildeInPath)", echo])

        let pipe = Pipe()
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/bash")
        process.arguments = arguments
        process.currentDirectoryURL = repo
        process.environment = env
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = pipe
        process.standardError = pipe
        if job == .game, let diagnostic = QALaunchConditions.record(arguments: arguments, repository: repo, environment: env) {
            appendLines([diagnostic])
        }
        // The reader owns a duplicate of the read end (closed by the reader at end of file).
        let readFD = dup(pipe.fileHandleForReading.fileDescriptor)
        do {
            try process.run()
        } catch {
            if readFD >= 0 { close(readFD) }
            state = .failed(error.localizedDescription)
            launchPreparation = nil
            appendLines([L10n.format("Could not start: %@", String(describing: error.localizedDescription))])
            return
        }
        let collector = OutputCollector()
        if readFD >= 0 {
            pumpOutput(from: readFD, into: collector)
        } else {
            collector.finish()
        }
        self.process = process
        self.collector = collector
        state = .running
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 100_000_000)
                guard let self else { return }
                if self.poll() { return }
            }
        }
    }

    /// SIGTERM; SIGKILL after 3 s. tools/macos/run.sh and run.sh exec into bb-probe (or forward
    /// TERM to it when mods are merged), so the game is the process we started.
    func stop() {
        guard let process, process.isRunning else { return }
        state = .stopping
        process.terminate()
        let pid = process.processIdentifier
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            guard let self, let current = self.process, current.processIdentifier == pid, current.isRunning else {
                return
            }
            kill(pid, SIGKILL)
        }
    }

    /// The app is quitting: ask the game to stop, as the Linux launcher does on close.
    func prepareForQuit() {
        cacheMaintenance.stop()
        modPreparation.stop()
        iniSaveTask?.cancel(); iniSaveTask = nil
        if process == nil {
            flushProfileSaves()
            try? saveIni()
        }
        process?.terminate()
    }

    /// Moves new output into the log; true once the game has exited and the log is complete.
    private func poll() -> Bool {
        guard let collector, let process else { return true }
        let (lines, ended) = collector.drain()
        if !lines.isEmpty { appendLines(lines) }
        if job == .game { synchronizeOfflineRestore() }
        if process.isRunning { return false }
        if !ended {
            // A leftover child (tee, a Python step) may still hold the pipe: wait briefly.
            let now = Date()
            if exitSeen == nil { exitSeen = now }
            if let seen = exitSeen, now.timeIntervalSince(seen) < 2 { return false }
        }
        let bySignal = process.terminationReason == .uncaughtSignal
        let status = process.terminationStatus
        self.process = nil
        self.collector = nil
        pollTask = nil
        state = .exited(status: status, bySignal: bySignal)
        launchPreparation = nil
        if job == .update {
            appendLines(["", status == 0 && !bySignal ? "— update finished —" : "— the update stopped (code \(status)) —"])
            // New code may bring new checks, mods or patches.
            refreshChecks()
            reloadRepositoryFiles()
            return true
        }
        appendLines(["", bySignal ? "— the game was stopped (signal \(status)) —" : "— the game exited (code \(status)) —"])
        // Pick up changes made in the in-game menu (it saves bbport.ini).
        reloadIni()
        refreshChangedInputs()
        scheduleCacheMaintenance()
        if prefs.cloudSaves {
            if !cloudSyncTimedOut { synchronizeCloudSaves() }
        } else { cleanSaveHistory() }
        return true
    }

    private func appendLines(_ lines: [String]) {
        var added: [LogLine] = []
        var progress = launchPreparation
        added.reserveCapacity(lines.count)
        for line in lines {
            progress?.consume(line)
            if job == .game && line == "Runtime: quickload switched to offline" { useOfflineAfterRestore() }
            if LaunchPreparationProgress.isFailure(line) || line.contains("STOP:") || line.contains("Traceback") || line.range(of: "error:", options: .caseInsensitive) != nil {
                lastProblem = line
            }
            added.append(LogLine(id: nextLineID, text: line))
            nextLineID += 1
        }
        if progress != launchPreparation { launchPreparation = progress }
        var all = logLines
        all.append(contentsOf: added)
        if all.count > Self.maxLogLines {
            all.removeFirst(all.count - Self.maxLogLines)
        }
        logLines = all
    }

    /// Help menu: the last run's log in Finder.
    func revealLastLog() {
        if FileManager.default.fileExists(atPath: lastRunLogURL.path) {
            NSWorkspace.shared.activateFileViewerSelecting([lastRunLogURL])
        } else {
            reveal(lastRunLogURL.deletingLastPathComponent())
        }
    }

    func clearLog() {
        logLines = []
    }

    func copyLog() {
        let text = logLines.map(\.text).joined(separator: "\n")
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

/// Web pages the app links to (Help menu, Updates).
enum Links {
    static let home = "https://github.com/WiredThings/blood-echoes"
    static var userGuide: String {
        let filename = L10n.language.hasPrefix("zh") ? "USER_GUIDE.zh-CN.md" : "USER_GUIDE.md"
        return "\(home)/blob/optimized/docs/\(filename)"
    }
    static let releases = "\(home)/releases"
    static let issues = "\(home)/issues"
    static let chineseTranslation = "https://www.nexusmods.com/bloodborne/mods/146?tab=files"

    @MainActor static func open(_ address: String) {
        if let url = URL(string: address) { NSWorkspace.shared.open(url) }
    }
}
