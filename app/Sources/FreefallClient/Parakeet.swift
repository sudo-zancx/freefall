import AVFoundation
import FluidAudio
import Foundation

/// NVIDIA's Parakeet TDT 0.6B v3 on the Neural Engine (FluidAudio, CoreML): it
/// hears a finished thought again, more accurately than Apple's recogniser.
/// Used only when its model is on this Mac (`freefall-client voice-model`);
/// nothing is fetched from here.
public actor Parakeet {
    public static let shared = Parakeet()
    private var asr: AsrManager?
    private var tried = false

    /// Where the model lives: ~/Library/Application Support/FluidAudio/Models/parakeet-tdt-0.6b-v3
    public static var folder: URL { AsrModels.defaultCacheDirectory(for: .v3) }
    public static var installed: Bool { AsrModels.modelsExist(at: folder, version: .v3) }

    /// Fetches the model (about 480 MB, from Hugging Face) once.
    public static func fetch() async throws -> URL {
        try await AsrModels.download(version: .v3)
    }

    /// Loads the model into memory, if it is here. False: Apple's words stand.
    @discardableResult
    public func load() async -> Bool {
        if asr != nil { return true }
        guard !tried, Self.installed else { return false }
        tried = true
        do {
            let models = try await AsrModels.load(from: Self.folder, version: .v3)
            let m = AsrManager(config: .default)
            try await m.loadModels(models)
            asr = m
            // The first run compiles for the Neural Engine: do it now, not on the first words.
            var state = TdtDecoderState.make()
            _ = try? await m.transcribe([Float](repeating: 0, count: 16000), decoderState: &state)
            return true
        } catch {
            FileHandle.standardError.write(Data("parakeet: \(error.localizedDescription)\n".utf8))
            return false
        }
    }

    /// `hear`, but never longer than `seconds`: a slow re-read must not hold up what was said.
    nonisolated public static func hearWithin(_ seconds: Double, _ samples: [Float]) async -> String? {
        await withTaskGroup(of: String?.self) { g in
            g.addTask { await Parakeet.shared.hear(samples) }
            g.addTask { try? await Task.sleep(for: .seconds(seconds)); return nil }
            let first = await g.next() ?? nil
            g.cancelAll()
            return first
        }
    }

    /// 16 kHz mono samples in, words out; nil when there is no model or it failed.
    public func hear(_ samples: [Float]) async -> String? {
        guard let asr, samples.count > 1600 else { return nil }
        var state = TdtDecoderState.make()
        guard let r = try? await asr.transcribe(samples, decoderState: &state) else { return nil }
        let text = r.text.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : text
    }

    /// Any PCM buffer as 16 kHz mono floats.
    nonisolated public static func samples(_ buffers: [AVAudioPCMBuffer]) -> [Float] {
        guard let first = buffers.first else { return [] }
        let target = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000, channels: 1, interleaved: false)!
        guard let c = AVAudioConverter(from: first.format, to: target) else { return [] }
        var out: [Float] = []
        for b in buffers {
            let room = AVAudioFrameCount(Double(b.frameLength) * 16000 / b.format.sampleRate + 64)
            guard let o = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: room) else { continue }
            var fed = false
            c.convert(to: o, error: nil) { _, status in
                status.pointee = fed ? .noDataNow : .haveData
                defer { fed = true }
                return fed ? nil : b
            }
            if let p = o.floatChannelData?[0] { out.append(contentsOf: UnsafeBufferPointer(start: p, count: Int(o.frameLength))) }
        }
        return out
    }
}
