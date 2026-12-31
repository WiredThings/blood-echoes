// SPDX-License-Identifier: GPL-2.0-or-later
import SwiftUI
import AppKit

enum LauncherTheme {
    static let gold = Color(red: 0.90, green: 0.78, blue: 0.59)
    static let base = Color(red: 0.075, green: 0.079, blue: 0.089)
    static let artwork = L10n.resources.url(forResource: "Eclipse", withExtension: "png").flatMap(NSImage.init(contentsOf:))
}

enum Page: String, CaseIterable {
    case home = "Common", settings = "Settings", manage = "Manage"
    var symbol: String {
        switch self {
        case .home: "square.grid.2x2"
        case .settings: "slider.horizontal.3"
        case .manage: "archivebox"
        }
    }
    var shortcut: KeyEquivalent { switch self { case .home: "1"; case .settings: "2"; case .manage: "3" } }
}
enum Topic: String {
    case display = "Display", graphics = "Graphics", metal = "Metal", language = "Language"
    case network = "Online", keys = "Hotkeys", files = "Game files", saves = "Saves"
    case mods = "Mods & patches", diagnostics = "Diagnostics"
    var icon: String {
        switch self {
        case .display: "display"
        case .graphics: "wand.and.stars"
        case .metal: "cpu"
        case .language: "globe"
        case .network: "network"
        case .keys: "gamecontroller"
        case .files: "folder"
        case .saves: "externaldrive"
        case .mods: "puzzlepiece.extension"
        case .diagnostics: "waveform.path.ecg"
        }
    }
}

struct ContentView: View {
    @EnvironmentObject var model: LauncherModel
    @Environment(\.openWindow) private var openWindow
    @State var page: Page = .home
    @State var settings: Topic = .display
    @State var management: Topic = .files
    private var disabled: Bool { model.isRunning || model.uiModBusy || model.saveBusy }
    private var topics: [Topic] {
        if page == .manage { return [.files, .saves, .mods, .diagnostics] }
        return [.display, .graphics, .metal, .language, .network, .keys].filter { $0 != .metal || model.prefs.renderer == "metal" }
    }

    var body: some View {
        VStack(spacing: 0) {
            banner
            tabs
            Divider()
            if page == .home {
                common
            } else {
                details(selection: page == .settings ? $settings : $management)
            }
            Divider()
            HStack(spacing: 9) {
                Image(systemName: model.prefs.cloudSaves ? "icloud" : "icloud.slash")
                    .foregroundStyle(LauncherTheme.gold)
                Text(L10n.key("iCloud Drive save sync"))
                Text(L10n.key(model.prefs.cloudSaves ? "On" : "Off"))
                if model.prefs.cloudSaves && !model.cloudSaveStatus.isEmpty {
                    Text("·")
                    Text(model.cloudSaveStatus).lineLimit(1).help(model.cloudSaveStatus)
                }
                Spacer()
                Text("v" + AppBuild.current.displayVersion).monospacedDigit().fixedSize()
            }
            .font(.callout).foregroundStyle(.white.opacity(0.72))
            .padding(.horizontal, 30).frame(height: 42)
        }
        .frame(minWidth: 818, minHeight: 656)
        .background(LauncherTheme.base)
        .preferredColorScheme(.dark).tint(LauncherTheme.gold)
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            model.refreshChangedInputs()
        }
    }

    private var banner: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                Rectangle().frame(width: 25, height: 1)
                Text("ARM64   /   " + model.prefs.cpuBackend.label.uppercased() + "   /   " + model.prefs.renderer.uppercased())
                    .font(.system(size: 11, weight: .medium)).tracking(2)
            }
            .foregroundStyle(LauncherTheme.gold)
            Text("Blood Echoes").font(.custom("Baskerville-SemiBold", size: 56))
                .tracking(0.6).foregroundStyle(Color(white: 0.98)).shadow(radius: 5)
            PlayBar().padding(.top, 8).frame(maxWidth: 622, alignment: .leading)
        }
        .padding(.leading, 36).padding(.top, 12)
        .frame(maxWidth: .infinity, minHeight: 208, maxHeight: 208, alignment: .leading)
        .background {
            GeometryReader { area in
                if let art = LauncherTheme.artwork {
                    Image(nsImage: art).resizable().scaledToFill()
                        .frame(width: area.size.width, height: area.size.height, alignment: .trailing).clipped()
                }
            }
            .overlay(LinearGradient(colors: [.black.opacity(0.48), .clear], startPoint: .leading, endPoint: .trailing))
            .overlay(LinearGradient(colors: [.clear, .black.opacity(0.55)], startPoint: .center, endPoint: .bottom))
            .ignoresSafeArea(edges: .top)
        }
    }

    private var tabs: some View {
        HStack(spacing: 28) {
            ForEach(Page.allCases, id: \.self) { item in
                Button { page = item } label: {
                    Label(L10n.key(item.rawValue), systemImage: item.symbol)
                        .font(.system(size: 15, weight: .medium))
                        .padding(.horizontal, 5).frame(height: 54).contentShape(Rectangle())
                        .foregroundStyle(item == page ? LauncherTheme.gold : .white.opacity(0.78))
                        .overlay(alignment: .bottom) {
                            if item == page { Rectangle().fill(LauncherTheme.gold).frame(height: 2) }
                        }
                }
                .keyboardShortcut(item.shortcut, modifiers: .command)
                .accessibilityAddTraits(item == page ? .isSelected : [])
            }
            Spacer()
            Button { openWindow(id: "log") } label: {
                Label(L10n.key("Game Log"), systemImage: "text.alignleft")
            }.foregroundStyle(.secondary)
        }
        .buttonStyle(.plain).padding(.horizontal, 30).background(.white.opacity(0.025))
    }

    private var common: some View {
        HStack(alignment: .top, spacing: 24) {
            panel("Display", more: .display) {
                row("Resolution", "rectangle.dashed") {
                    if model.prefs.ultrawide {
                        menu("Resolution", $model.prefs.wideResolution, Catalog.wideResolutions)
                    } else {
                        menu("Resolution", $model.prefs.resolution, Catalog.outputResolutions)
                    }
                }
                Divider()
                row("Frame rate", "speedometer") { menu("Frame rate", $model.prefs.fpsMode, Catalog.fpsModes) }
                Divider()
                row("Fullscreen", "arrow.up.left.and.arrow.down.right") {
                    Toggle(L10n.key("Fullscreen"), isOn: $model.prefs.fullscreen).labelsHidden()
                }
                Divider()
                jump("Graphics", "wand.and.stars") { settings = .graphics; page = .settings }
            }
            panel("Game", more: .files) {
                row("Game language", "globe") { menu("Game language", $model.prefs.language, Catalog.languages) }
                Divider()
                row("Quicksave", "externaldrive") {
                    Toggle(L10n.key("Quicksave"), isOn: $model.prefs.quicksave).labelsHidden()
                }
                Divider()
                jump("Online", "network", value: model.prefs.online ? "On" : "Off") {
                    settings = .network; page = .settings
                }
                Divider()
                jump("Save Manager", "clock.arrow.circlepath") { openWindow(id: "saves") }
            }
        }
        .toggleStyle(.switch).controlSize(.small)
        .frame(maxWidth: 1120)
        .padding(.horizontal, 32).padding(.vertical, 25)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
    }
    private func panel<Rows: View>(_ name: String, more: Topic, @ViewBuilder rows: () -> Rows) -> some View {
        VStack(spacing: 12) {
            HStack {
                Text(L10n.key(name)).font(.system(size: 16, weight: .semibold))
                Spacer()
                Button {
                    if more == .files { page = .manage; management = more }
                    else { page = .settings; settings = more }
                } label: {
                    HStack(spacing: 5) {
                        Text(L10n.key(more == .files ? "Game files" : "Display settings"))
                        Image(systemName: "chevron.right").font(.caption)
                    }.foregroundStyle(LauncherTheme.gold)
                }.buttonStyle(.plain).font(.system(size: 12))
            }
            VStack(spacing: 0) { rows() }
                .padding(.horizontal, 18)
                .background(.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.white.opacity(0.08)))
                .disabled(disabled)
        }.frame(maxWidth: .infinity)
    }
    private func row<T: View>(_ name: String, _ icon: String, @ViewBuilder control: () -> T) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon).frame(width: 20).foregroundStyle(LauncherTheme.gold)
            Text(L10n.key(name)).fixedSize()
            Spacer(minLength: 2)
            control()
        }
        .font(.system(size: 14)).frame(minHeight: 48, maxHeight: 68).contentShape(Rectangle())
    }
    private func jump(_ name: String, _ icon: String, value: String? = nil, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            row(name, icon) {
                if let value { Text(L10n.key(value)).foregroundStyle(.secondary) }
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.secondary)
            }
        }.buttonStyle(.plain)
    }
    private func menu(_ name: String, _ binding: Binding<String>, _ options: [Choice<String>]) -> some View {
        Picker(L10n.key(name), selection: binding) {
            ForEach(options) { Text(L10n.key($0.label)).tag($0.value) }
        }.labelsHidden().controlSize(.regular).frame(maxWidth: 180, alignment: .trailing)
    }

    private func details(selection: Binding<Topic>) -> some View {
        HStack(spacing: 0) {
            ScrollView {
                VStack(spacing: 4) {
                    ForEach(topics, id: \.self) { topic in
                        let selected = selection.wrappedValue == topic
                        Button { selection.wrappedValue = topic } label: {
                            HStack(spacing: 12) {
                                Image(systemName: topic.icon).frame(width: 19)
                                Text(L10n.key(topic.rawValue))
                                Spacer()
                            }.padding(.horizontal, 12).frame(height: 37)
                                .foregroundStyle(selected ? LauncherTheme.gold : .white.opacity(0.82))
                                .background(LauncherTheme.gold.opacity(selected ? 0.11 : 0), in: RoundedRectangle(cornerRadius: 7))
                                .contentShape(Rectangle())
                        }.buttonStyle(.plain).accessibilityAddTraits(selected ? .isSelected : [])
                    }
                }.padding(16)
            }.frame(width: 195)
            Divider()
            Form { sections(selection.wrappedValue) }
                .formStyle(.grouped).scrollContentBackground(.hidden)
                .toggleStyle(.checkbox).disabled(disabled).id(selection.wrappedValue)
        }
    }
    @ViewBuilder private func sections(_ topic: Topic) -> some View {
        switch topic {
        case .display: BasicDisplaySection(); FrameRateSection(); DisplaySection()
        case .graphics: UpscalerSection().disabled(model.prefs.ultrawide); EffectsSection(); PerformanceSection()
        case .language: LanguageSection()
        case .keys: KeyLegend()
        case .network: OnlineSection()
        case .metal: MetalOptimizationSection()
        case .files:
            if model.repoCheck.level != .ok { RepositoryProblemSection() }
            GameSection()
            Section { Button(L10n.key("Show the Data Folder")) { model.reveal(model.dataURL) } }
        case .saves: QuicksaveSection(); AdvancedGameSection()
        case .mods: ModsSection(); PatchesSection()
        case .diagnostics:
            Section { Button(L10n.key("Show the Last Run's Log")) { model.revealLastLog() } }
            DeveloperSection()
        }
    }
}

struct LaunchStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    let stop: Bool
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 16, weight: .semibold))
            .frame(width: 175, height: 46).foregroundStyle(Color(white: 0.09))
            .background((stop ? Color(red: 0.97, green: 0.56, blue: 0.50) : LauncherTheme.gold).gradient, in: RoundedRectangle(cornerRadius: 8))
            .opacity(!enabled ? 0.48 : configuration.isPressed ? 0.75 : 1)
            .contentShape(Rectangle())
    }
}
