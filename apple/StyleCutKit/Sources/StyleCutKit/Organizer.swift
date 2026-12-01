import Foundation

/// Where an asset belongs inside a production folder — derived from IDs, never from filenames.
/// Mirrors Production.destination_for in backend/stylecut/production.py.
public enum Organizer {
    public static func destinationFolder(for asset: MediaAsset, in m: ProductionManifest) -> String {
        switch asset.kind {
        case "shared":
            return "Shared/\(asset.category ?? "other")"
        case "song_audio":
            if let s = m.songs.first(where: { $0.audioAssetId == asset.assetId }) { return "Songs/\(s.folderName ?? s.songId)/Audio" }
            return "Unassigned/Audio"
        case "reference_image":
            if let a = m.angles.first(where: { $0.referenceImageAssetId == asset.assetId }) { return "Angles/\(a.folderName ?? a.angleId)" }
            return "Unassigned/Images"
        default:
            if let t = m.takes.first(where: { $0.assetId == asset.assetId }),
               let s = m.songs.first(where: { $0.songId == t.songId }), let a = m.angles.first(where: { $0.angleId == t.angleId }) {
                return "Songs/\(s.folderName ?? s.songId)/\(a.folderName ?? a.angleId)"
            }
            return "Unassigned"
        }
    }

    /// File name inside the folder: "<Song>_<Angle>_T<n>_<short id>.<ext>" for takes, else original name
    /// prefixed with a short id to avoid collisions. Original names stay in the manifest.
    public static func fileName(for asset: MediaAsset, in m: ProductionManifest) -> String {
        let ext = (asset.originalFilename as NSString).pathExtension
        let short = String(asset.assetId.prefix(8))
        if let t = m.takes.first(where: { $0.assetId == asset.assetId }),
           let s = m.songs.first(where: { $0.songId == t.songId }), let a = m.angles.first(where: { $0.angleId == t.angleId }) {
            return "\(s.folderName ?? "Song")_\(a.folderName ?? "Angle")_T\(t.takeNumber)_\(short).\(ext.isEmpty ? "mov" : ext)"
        }
        let base = (asset.originalFilename as NSString).deletingPathExtension
        return "\(Slug.make(base, fallback: "file"))_\(short)\(ext.isEmpty ? "" : "." + ext)"
    }
}
