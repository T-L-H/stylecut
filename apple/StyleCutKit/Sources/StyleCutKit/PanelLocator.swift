import CoreGraphics
import Foundation

/// Which Premiere panel a click landed in, from the text recognised on screen around it (Premiere's panels are opaque
/// to Accessibility). Used by StyleCut Bridge's Learning Session capture (docs/PLAN.md phase 19).
public enum PanelLocator {
    public static let panelNames = ["Program", "Source", "Effect Controls", "Effects", "Project", "Media Browser", "Essential Graphics",
                                    "Properties", "History", "Lumetri Color", "Lumetri Scopes", "Audio Clip Mixer", "Audio Track Mixer",
                                    "Essential Sound", "Info", "Markers", "Graphics Templates", "Text", "Libraries", "Metadata",
                                    "Captions", "Timecode", "Productions", "Learn", "Reference Monitor"]

    /// The panel a tab label names: a known panel ("Program: Seq" → Program), else "Timeline" when it reads like one
    /// of the project's sequence names (text recognition garbles some letters: "N t Live Test").
    public static func panelName(forLabel label: String, sequenceNames: [String]) -> String? {
        if let n = panelNames.first(where: { label.hasPrefix($0) }) { return n }
        let l = normalized(label)
        guard l.count >= 6 else { return nil }
        for name in sequenceNames {
            let n = String(normalized(name).prefix(l.count + 2))
            if n.count >= 6, editDistance(l, n) <= max(2, l.count / 5) { return "Timeline" }
        }
        return nil
    }

    /// The panel labels in one line of recognised text. Text recognition often reads a row of tabs as one line
    /// ("Source: (no clips)  Effect Controls"), so every panel name that starts a word gets its own label, its rect
    /// cut from the line's by character position; else the whole line may name a sequence (a Timeline tab).
    public static func labels(text: String, rect: CGRect, sequenceNames: [String]) -> [(String, CGRect)] {
        let chars = Array(text)
        guard !chars.isEmpty else { return [] }
        var found: [(Int, String)] = []
        var i = 0
        while i < chars.count {
            let wordStart = i == 0 || !(chars[i - 1].isLetter || chars[i - 1].isNumber)
            if wordStart, let (n, len) = match(Array(chars[i...])) {
                found.append((i, n))
                i += len
            } else {
                i += 1
            }
        }
        if found.isEmpty {
            return panelName(forLabel: text, sequenceNames: sequenceNames).map { [($0, rect)] } ?? []
        }
        let w = rect.width / CGFloat(chars.count)
        return found.enumerated().map { k, f in
            let end = k + 1 < found.count ? found[k + 1].0 : chars.count
            return (f.1, CGRect(x: rect.minX + CGFloat(f.0) * w, y: rect.minY, width: CGFloat(end - f.0) * w, height: rect.height))
        }
    }

    /// The panel name `chars` starts with, and how many characters of it that took. Exact for short names; a long
    /// name may differ by a few letters (live: the hovered "Effect Controls" tab read as "Effect" + "ntrols").
    static func match(_ chars: [Character]) -> (String, Int)? {
        let text = String(chars)
        for n in panelNames.sorted(by: { $0.count > $1.count }) where text.hasPrefix(n) { return (n, n.count) }
        let lower = Array(text.lowercased())
        var best: (String, Int, Int)? = nil
        for n in panelNames where n.count >= 10 {
            let target = n.lowercased()
            let allowed = n.count / 5
            let lo = max(1, n.count - allowed), hi = min(lower.count, n.count + allowed)
            guard lo <= hi else { continue }
            for len in lo...hi {
                // the candidate must end at a word end
                if len < lower.count, lower[len].isLetter || lower[len].isNumber { continue }
                let d = editDistance(String(lower[0..<len]), target)
                if d <= allowed, best == nil || d < best!.2 { best = (n, len, d) }
            }
        }
        return best.map { ($0.0, $0.1) }
    }

    /// Text recognition splits one tab label into pieces when part of it is underlined or hovered: pieces on the same
    /// row with a small gap between them are joined (with a space) before looking for panel names.
    public static func joinRows(_ lines: [(String, CGRect)], maxGap: CGFloat = 20) -> [(String, CGRect)] {
        var out: [(String, CGRect)] = []
        for l in lines.sorted(by: { ($0.1.minY, $0.1.minX) < ($1.1.minY, $1.1.minX) }) {
            if let i = out.lastIndex(where: { abs($0.1.midY - l.1.midY) < 4 && l.1.minX >= $0.1.maxX - 2 && l.1.minX - $0.1.maxX < maxGap }) {
                out[i] = (out[i].0 + " " + l.0, out[i].1.union(l.1))
            } else {
                out.append(l)
            }
        }
        return out
    }

    /// The panel a click is in: the tab label at or above it, starting left of it (a panel's tabs sit at its top-left),
    /// preferring the closest row and, in that row, the label nearest to the left. `labels` are panel names with the
    /// label's rect, in screen points with a top-left origin.
    public static func panel(at p: CGPoint, labels: [(String, CGRect)]) -> String? {
        let tabs = labels.filter { $0.1.minY <= p.y && $0.1.minX <= p.x + 4 && p.x - $0.1.minX < 900 && p.y - $0.1.maxY < 900 }
        func score(_ r: CGRect) -> CGFloat { max(0, p.y - r.maxY) + max(0, p.x - r.minX) * 0.3 }
        return tabs.min { score($0.1) < score($1.1) }?.0
    }

    public static func normalized(_ s: String) -> String { String(s.lowercased().filter { $0.isLetter || $0.isNumber }) }

    static func editDistance(_ a: String, _ b: String) -> Int {
        let a = Array(a), b = Array(b)
        if a.isEmpty || b.isEmpty { return max(a.count, b.count) }
        var prev = Array(0...b.count)
        for i in 1...a.count {
            var cur = [i] + Array(repeating: 0, count: b.count)
            for j in 1...b.count {
                cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] == b[j - 1] ? 0 : 1))
            }
            prev = cur
        }
        return prev[b.count]
    }
}
