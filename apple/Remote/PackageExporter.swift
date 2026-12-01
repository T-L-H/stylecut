import Foundation
import StyleCutKit

/// AirDrop fallback (docs/PROTOCOL.md): <Name>.stylecutpkg = zip of manifest.json + media/<assetId>.<ext>.
/// The manifest carries each file's SHA-256 so the Bridge can verify every file it imports.
enum PackageExporter {
    @MainActor
    static func export(_ p: ProductionStore, model: RemoteModel) throws -> URL {
        var store = p
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("pkg-\(UUID().uuidString)/\(store.manifest.production.folderName ?? "Production")")
        let media = tmp.appendingPathComponent("media")
        try FileManager.default.createDirectory(at: media, withIntermediateDirectories: true)
        for (i, a) in store.manifest.assets.enumerated() {
            guard let src = model.fileURL(for: a, in: p) else { continue }
            let ext = (a.originalFilename as NSString).pathExtension
            try FileManager.default.linkItem(at: src, to: media.appendingPathComponent("\(a.assetId).\(ext.isEmpty ? "mov" : ext)"))
            if a.sha256 == nil { store.manifest.assets[i].sha256 = try FileHash.sha256(of: src) }
        }
        try JSONEncoder.stylecut.encode(store.manifest).write(to: tmp.appendingPathComponent("manifest.json"))
        // NSFileCoordinator's .forUploading produces a zip of a directory.
        var zipURL: URL?
        var coordError: NSError?
        var copyError: Error?
        NSFileCoordinator().coordinate(readingItemAt: tmp, options: .forUploading, error: &coordError) { zipped in
            let out = FileManager.default.temporaryDirectory.appendingPathComponent("\(tmp.lastPathComponent).stylecutpkg")
            do {
                try? FileManager.default.removeItem(at: out)
                try FileManager.default.copyItem(at: zipped, to: out)
                zipURL = out
            } catch { copyError = error }
        }
        if let e = coordError ?? (copyError as NSError?) { throw e }
        guard let z = zipURL else { throw CocoaError(.fileWriteUnknown) }
        return z
    }
}
