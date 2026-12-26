// SPDX-License-Identifier: GPL-2.0-or-later
// Game folder and repository checks, and the mod / third-party patch discovery of
// scripts/mods.py and scripts/patches.py (the launcher's lists; run.sh does the real work).
import Foundation

struct Check: Equatable {
    enum Level { case ok, warning, error }
    var level: Level
    private var literal: String
    private var messageKey: String?
    private var arguments: [String]
    init(level: Level, message: String) {
        self.level = level; literal = message; messageKey = nil; arguments = []
    }
    init(level: Level, key: String, arguments: [String] = []) {
        self.level = level; literal = ""; messageKey = key; self.arguments = arguments
    }
    func localizedMessage(language: String? = nil) -> String {
        guard let messageKey else { return literal }
        return String(format: L10n.key(messageKey, language: language),
            locale: Locale(identifier: language ?? L10n.language), arguments: arguments.map { $0 as CVarArg })
    }
    var message: String {
        get { localizedMessage() }
        set { literal = newValue; messageKey = nil; arguments = [] }
    }
    /// Play stays available with warnings (the check may be stricter than the port).
    var allowsPlay: Bool { level != .error }
}

private func isDirectory(_ url: URL) -> Bool {
    var directory: ObjCBool = false
    return FileManager.default.fileExists(atPath: url.path, isDirectory: &directory) && directory.boolValue
}

private func isFile(_ url: URL) -> Bool {
    var directory: ObjCBool = false
    return FileManager.default.fileExists(atPath: url.path, isDirectory: &directory) && !directory.boolValue
}

private func entries(of folder: URL) -> [URL] {
    (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
}

// MARK: - Game folder

/// Title IDs of Bloodborne (scripts/patches.py BLOODBORNE_IDS).
let bloodborneTitleIDs: Set<String> = ["CUSA00207", "CUSA00208", "CUSA00900", "CUSA01363", "CUSA03173", "CUSA03023"]

/// String and integer values of a PS4 param.sfo (scripts/prepare.py sfo()).
func readSFO(_ url: URL) -> [String: String]? {
    guard let data = try? Data(contentsOf: url), data.count >= 20 else { return nil }
    let bytes = [UInt8](data)
    guard bytes[0] == 0, bytes[1] == 0x50, bytes[2] == 0x53, bytes[3] == 0x46 else { return nil }
    func u16(_ offset: Int) -> Int {
        Int(bytes[offset]) | (Int(bytes[offset + 1]) << 8)
    }
    func u32(_ offset: Int) -> Int {
        let low = Int(bytes[offset]) | (Int(bytes[offset + 1]) << 8)
        let high = (Int(bytes[offset + 2]) << 16) | (Int(bytes[offset + 3]) << 24)
        return low | high
    }
    let keyTable = u32(8)
    let dataTable = u32(12)
    let count = u32(16)
    var result: [String: String] = [:]
    for index in 0..<count {
        let entry = 20 + index * 16
        guard entry + 16 <= bytes.count else { break }
        let keyStart = keyTable + u16(entry)
        let format = u16(entry + 2)
        let size = u32(entry + 4)
        let dataStart = dataTable + u32(entry + 12)
        guard keyStart < bytes.count, dataStart + size <= bytes.count else { continue }
        let keyEnd = bytes[keyStart...].firstIndex(of: 0) ?? bytes.count
        let key = String(decoding: bytes[keyStart..<keyEnd], as: UTF8.self)
        if format == 0x0404 {
            if size >= 4 { result[key] = String(u32(dataStart)) }
        } else {
            var value = Array(bytes[dataStart..<(dataStart + size)])
            while value.last == 0 { value.removeLast() }
            result[key] = String(decoding: value, as: UTF8.self)
        }
    }
    return result
}

/// The Linux launcher only requires eboot.bin; the title and version are reported as warnings.
func checkGameFolder(_ path: String) -> Check {
    if path.isEmpty {
        return Check(level: .error, key: "Not chosen: pick the folder with eboot.bin")
    }
    let folder = URL(fileURLWithPath: path, isDirectory: true)
    if !isDirectory(folder) {
        return Check(level: .error, key: "The folder does not exist")
    }
    if !isFile(folder.appendingPathComponent("eboot.bin")) {
        return Check(level: .error, key: "No eboot.bin in the folder")
    }
    guard let sfo = readSFO(folder.appendingPathComponent("sce_sys/param.sfo")) else {
        return Check(level: .warning, key: "eboot.bin found; sce_sys/param.sfo is missing or unreadable")
    }
    let title = sfo["TITLE_ID"] ?? "?"
    let version = sfo["APP_VER"] ?? "?"
    if !bloodborneTitleIDs.contains(title) {
        return Check(level: .warning, key: "eboot.bin found, but the title is %@, not Bloodborne", arguments: [title])
    }
    if version != "01.09" {
        return Check(level: .warning,
                     key: "%@ version %@ found; the port expects 01.09 (the game merged with update 1.09)", arguments: [title, version])
    }
    return Check(level: .ok, key: "Bloodborne %@, version %@", arguments: [title, version])
}

// MARK: - Repository

/// The repository root: has tools/macos/run.sh.
func isRepository(_ url: URL) -> Bool {
    isFile(url.appendingPathComponent("tools/macos/run.sh"))
}

/// A repository above `start` (the app bundle sits in <repo>/out when not moved).
func findRepository(above start: URL) -> URL? {
    var url = start.standardizedFileURL
    for _ in 0..<6 {
        if isRepository(url) { return url }
        let parent = url.deletingLastPathComponent()
        if parent.path == url.path { break }
        url = parent
    }
    return nil
}

func checkRepository(_ url: URL?) -> Check {
    guard let url else {
        return Check(level: .error,
                     key: "bbport repository not found: rebuild with tools/macos/build_launcher.sh or set it in Settings")
    }
    if !isRepository(url) {
        return Check(level: .error, key: "%@ has no tools/macos/run.sh: set the repository in Settings", arguments: [url.path])
    }
    if !FileManager.default.isExecutableFile(atPath: url.appendingPathComponent("out/bb-probe").path) {
        return Check(level: .error, key: "The port is not built yet: run bash tools/macos/build.sh in Terminal")
    }
    if !isFile(url.appendingPathComponent("deps-x86_64/env.sh")) {
        return Check(level: .warning, key: "deps-x86_64/env.sh is missing: run bash tools/macos/setup_deps.sh")
    }
    return Check(level: .ok, message: url.path)
}

/// The launcher must never silently fall back to the old in-process renderer.
func checkOptimizedEngine(_ repo: URL?, packaged: Bool, renderer: String = "vulkan", rosettaAvailable: Bool? = nil, cpuBackend: CPUBackend = .fex, capabilities: LauncherRuntime? = nil) -> Check {
    guard let repo, isRepository(repo), isFile(repo.appendingPathComponent("tools/macos/run_optimized.sh")) else {
        return Check(level: .error, key: "Choose the optimized source checkout in Settings.")
    }
    let native = packaged || isFile(repo.appendingPathComponent("src/runtime_quicksave_bindings.h"))
            ? repo : repo.appendingPathComponent("out/native-05-checkout").resolvingSymlinksInPath()
    let bin = native.appendingPathComponent(packaged ? "bin" : "out")
    let runtime = capabilities ?? LauncherRuntime.load(from: repo)
    if cpuBackend == .bbcpu && (!packaged || !runtime.cpuBackends.contains(.bbcpu)) {
        return Check(level: .error, key: "The selected CPU backend is not included in this build.")
    }
    if !runtime.supports(renderer: renderer) {
        return Check(level: .error, key: "This ARM64 runtime currently supports Metal only.")
    }
    for path in renderer == "metal" ? ["bb-probe-metal"] : ["bb-probe", "gpu-arm64/bb-gpu"] {
        if !FileManager.default.isExecutableFile(atPath: bin.appendingPathComponent(path).path) {
            return Check(level: .error, key: "The optimized native build is missing. See Settings for the source checkout.")
        }
    }
    for path in renderer == "metal" ? ["gpu-metal/libbbgpu.dylib"] : ["gpu/libbbgpu.dylib", "gpu-arm64/libbbgpu.dylib"] {
        if !isFile(bin.appendingPathComponent(path)) {
            return Check(level: .error, key: "The optimized renderer libraries are missing.")
        }
    }
    for path in renderer == "metal" ? [] : ["lib/libvulkan.1.dylib", "lib/kosmickrisp/kosmickrisp_mesa_icd.json"] {
        if !isFile(native.appendingPathComponent("deps-arm64").appendingPathComponent(path)) {
            return Check(level: .error, key: "The native graphics driver is missing.")
        }
    }
    if packaged {
        if !FileManager.default.isExecutableFile(atPath: repo.appendingPathComponent("python/bin/python3").path) {
            return Check(level: .error, key: "The app is incomplete: its bundled runtime is missing.")
        }
        if runtime.isNativeArm64 {
            if cpuBackend == .bbcpu && !hasBbcpuExecutionRole(repo) {
                return Check(level: .error, key: "The selected CPU backend is not included in this build.")
            }
            // Metadata alone cannot remove an architecture prerequisite. Confirm
            // the declared native entry/host and mandatory independent renderer.
            for (path, kind) in [("bb-probe-metal", UInt32(2)), ("gpu-metal/libbbgpu.dylib", 6),
                                 ("gpu-metal-arm64/bb-gpu", 2), ("gpu-metal-arm64/libbbgpu.dylib", 6)] {
                if !isThinARM64MachO(bin.appendingPathComponent(path), kind: kind) {
                    return Check(level: .error, key: "The ARM64 runtime is incomplete or has the wrong architecture.")
                }
            }
            if runtime.automaticMetalPreparation {
                for path in ["game-pso-preparer", "game-module-preparer"] {
                    if !isThinARM64MachO(bin.appendingPathComponent(path), kind: 2) {
                        return Check(level: .error, key: "The ARM64 runtime is incomplete or has the wrong architecture.")
                    }
                }
                if !isFile(repo.appendingPathComponent("GAME-PSO-COMPONENT.json")) {
                    return Check(level: .error, key: "The ARM64 runtime is incomplete or has the wrong architecture.")
                }
            }
        } else if !(rosettaAvailable ?? FileManager.default.fileExists(atPath: rosettaPath)) {
            return Check(level: .error, key: "Install Rosetta 2 to run the game. See Help → User Guide.")
        }
    } else if findPython() == nil {
        return Check(level: .error, key: "Python 3 is required to prepare the game.")
    }
    return Check(level: .ok, key: "Optimized native renderer ready")
}

/// Cheap UI preflight only; the existing signed runtime/component admission still
/// verifies full artifacts and actual load edges before executing them.
private func hasBbcpuExecutionRole(_ root: URL) -> Bool {
    // UI preflight only. The launcher hook still authenticates the complete
    // role/dependency/source closure before preparation or exec.
    guard let data = try? Data(contentsOf: root.appendingPathComponent("BBCPU-COMPONENT.json")),
          let doc = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let schema = doc["schema"] as? Int, [1, 2].contains(schema),
          doc["backend"] as? String == "bbcpu",
          let development = doc["development_only"] as? Bool,
          development || ((try? Data(contentsOf: root.appendingPathComponent("NATIVE-METAL.json"))).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }?["production"] as? Bool == true && schema == 2),
          let cpu = doc["cpu"] as? [String: String], let path = cpu["path"],
          !path.hasPrefix("/"), !path.split(separator: "/").contains("..") else { return false }
    let base = root.resolvingSymlinksInPath().standardizedFileURL
    let executable = base.appendingPathComponent(path).standardizedFileURL
    guard executable.path.hasPrefix(base.path + "/"),
          executable == executable.resolvingSymlinksInPath(),
          FileManager.default.isExecutableFile(atPath: executable.path) else { return false }
    return isThinARM64MachO(executable, kind: 2)
}

private func isThinARM64MachO(_ url: URL, kind: UInt32) -> Bool {
    if kind == 2 && !FileManager.default.isExecutableFile(atPath: url.path) { return false }
    guard let file = try? FileHandle(forReadingFrom: url) else { return false }
    defer { try? file.close() }
    guard let data = try? file.read(upToCount: 16), data.count == 16 else { return false }
    let words = data.withUnsafeBytes { raw in
        (0..<4).map { raw.loadUnaligned(fromByteOffset: $0 * 4, as: UInt32.self).littleEndian }
    }
    return words[0] == 0xfeedfacf && words[1] == 0x0100000c && words[3] == kind
}

// MARK: - Release app

/// Where Rosetta 2 lives once installed.
private let rosettaPath = "/Library/Apple/usr/share/rosetta/rosetta"

/// The python3 run.sh would find: Homebrew's, python.org's, or the Command Line Tools' or
/// Xcode's (/usr/bin/python3 only asks to install the Command Line Tools without them).
func findPython() -> String? {
    let candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                      "/Library/Developer/CommandLineTools/usr/bin/python3",
                      "/Applications/Xcode.app/Contents/Developer/usr/bin/python3"]
    return candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
}

/// The game engine inside the release app (tools/macos/package.sh) and what it needs from macOS.
func checkEngine(_ url: URL?, version: String) -> Check {
    guard let url, FileManager.default.isExecutableFile(atPath: url.appendingPathComponent("bin/bb-probe").path) else {
        return Check(level: .error, key: "The app is incomplete: download it again")
    }
    // Opened straight from Downloads, macOS runs a read-only copy of the app from a random place.
    if Bundle.main.bundlePath.contains("/AppTranslocation/") {
        return Check(level: .error,
                     key: "Move Blood Echoes into the Applications folder (drag it there in Finder), then open it again")
    }
    if !FileManager.default.fileExists(atPath: rosettaPath) {
        return Check(level: .warning,
                     key: "Rosetta 2 seems to be missing. In Terminal: softwareupdate --install-rosetta --agree-to-license")
    }
    if findPython() == nil {
        return Check(level: .warning,
                     key: "Python 3 seems to be missing. In Terminal: xcode-select --install")
    }
    return Check(level: .ok, message: version.isEmpty ? L10n.key("Built-in engine") : L10n.format("Built-in engine, version %@", String(describing: version)))
}

// MARK: - Mods (scripts/mods.py)

/// Top-level folders of the game's dvdroot_ps4.
private let gameFolders: Set<String> = ["action", "chr", "event", "facegen", "font", "map", "menu", "movie",
                                        "msg", "mtd", "obj", "other", "param", "paramdef", "parts", "remo",
                                        "script", "sfx", "shader", "sound"]

/// `name` inside `folder`, matched case-insensitively (mods.py child()).
private func child(_ folder: URL, _ name: String) -> URL {
    let lowered = name.lowercased()
    return entries(of: folder).first { $0.lastPathComponent.lowercased() == lowered }
        ?? folder.appendingPathComponent(name)
}

/// mods.py content_root() != None: a layout run.sh accepts.
private func hasModLayout(_ folder: URL, depth: Int = 0) -> Bool {
    guard depth < 8, isDirectory(folder) else { return false }
    for wrapper in ["", "app0", "CUSA03173"] {
        let base = wrapper.isEmpty ? folder : child(folder, wrapper)
        if isDirectory(child(base, "dvdroot_ps4")) { return true }
    }
    let visible = entries(of: folder).filter { !$0.lastPathComponent.hasPrefix(".") }
    let folders = visible.filter(isDirectory)
    if !folders.isEmpty && folders.allSatisfy({ gameFolders.contains($0.lastPathComponent.lowercased()) }) {
        return true
    }
    let ignored: Set<String> = ["txt", "md", "jpg", "png", "ini"]
    let files = visible.filter { isFile($0) && !ignored.contains($0.pathExtension.lowercased()) }
    if folders.count == 1 && files.isEmpty {
        return hasModLayout(folders[0], depth: depth + 1)
    }
    return false
}

/// Mod folder names, sorted as mods.py discover() does.
func discoverMods(in root: URL) -> [String] {
    guard isDirectory(root) else { return [] }
    let names = entries(of: root).filter { isDirectory($0) && hasModLayout($0) }.map(\.lastPathComponent)
    return names.sorted { ($0.lowercased(), $0) < ($1.lowercased(), $1) }
}

// MARK: - Third-party patches (scripts/patches.py external_patches)

struct PatchMetadata {
    let key: String
    let name: String
    let author: String?
    let note: String?
    let enabledByDefault: Bool
}

/// Collects <ID> texts and <Metadata> attributes of a shadPS4 patch file.
private final class PatchFileReader: NSObject, XMLParserDelegate {
    var ids: Set<String> = []
    var metadata: [[String: String]] = []
    private var inID = false
    private var idText = ""

    func parser(_ parser: XMLParser, didStartElement elementName: String, namespaceURI: String?,
                qualifiedName qName: String?, attributes attributeDict: [String: String] = [:]) {
        if elementName == "ID" {
            inID = true
            idText = ""
        } else if elementName == "Metadata" {
            metadata.append(attributeDict)
        }
    }

    func parser(_ parser: XMLParser, foundCharacters string: String) {
        if inID { idText += string }
    }

    func parser(_ parser: XMLParser, didEndElement elementName: String, namespaceURI: String?,
                qualifiedName qName: String?) {
        if elementName == "ID" {
            inID = false
            let id = idText.trimmingCharacters(in: .whitespacesAndNewlines)
            if !id.isEmpty { ids.insert(id) }
        }
    }
}

/// Patches for version 01.09's eboot.bin in directory/*.xml, keyed "<file name>/<patch name>"
/// (the patches.json selection). The repository's own patches/Bloodborne.xml is skipped.
func discoverPatches(in directory: URL, builtIn: URL) -> [PatchMetadata] {
    guard isDirectory(directory) else { return [] }
    let skip = builtIn.resolvingSymlinksInPath().path
    let files = entries(of: directory)
        .filter { $0.pathExtension == "xml" && isFile($0) }
        .sorted { $0.lastPathComponent < $1.lastPathComponent }
    var found: [PatchMetadata] = []
    for file in files where file.resolvingSymlinksInPath().path != skip {
        guard let parser = XMLParser(contentsOf: file) else { continue }
        let reader = PatchFileReader()
        parser.delegate = reader
        guard parser.parse() else { continue }
        if !reader.ids.isEmpty && reader.ids.isDisjoint(with: bloodborneTitleIDs) { continue }
        for meta in reader.metadata where meta["AppVer"] == "01.09" && (meta["AppElf"] ?? "eboot.bin") == "eboot.bin" {
            let name = meta["Name"] ?? "None"
            found.append(PatchMetadata(
                key: "\(file.lastPathComponent)/\(name)",
                name: name,
                author: meta["Author"].flatMap { $0.isEmpty ? nil : $0 },
                note: meta["Note"].flatMap { $0.isEmpty ? nil : $0.replacingOccurrences(of: "\\n", with: "\n") },
                enabledByDefault: (meta["isEnabled"] ?? "false").lowercased() == "true"))
        }
    }
    return found
}
