// SPDX-License-Identifier: GPL-2.0-or-later
import Foundation

/// Folder/config membership follows scripts/mods.py's exact string semantics.
/// Swift's canonical Unicode equality can also match a *different* spelling in
/// JSON, even on a volume that cannot store both spellings as sibling folders.
enum ModSelection {
    struct Entry {
        let name: String
        let isOn: Bool
    }

    static func entries(available: [String], order: [String], disabled: [String]) -> [Entry] {
        let availableNames = Set(available.map { Data($0.utf8) })
        let disabledNames = Set(disabled.map { Data($0.utf8) })
        var seen = Set<Data>()
        return (order + available).compactMap { name in
            let identity = Data(name.utf8)
            guard availableNames.contains(identity), seen.insert(identity).inserted else { return nil }
            return Entry(name: name, isOn: !disabledNames.contains(identity))
        }
    }
}
