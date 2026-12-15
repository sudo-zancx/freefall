import AVFoundation
import Foundation
import Speech

/// A call with Freefall: the microphone stays open and everything said comes
/// out as text, recognised on this Mac. Nothing is recorded or sent anywhere.
@available(macOS 26.0, *)
@MainActor
public final class VoiceCall {
    public var onHeard: ((String) -> Void)?  // what is being said, as it is said
    public var onSaid: ((String) -> Void)?  // a finished thought
    public var onLevel: ((Double) -> Void)?
    public var onEnd: ((String?) -> Void)?  // nil, or why it could not go on

    private let engine = AVAudioEngine()
    private var analyzer: SpeechAnalyzer?
    private var feed: AsyncStream<AnalyzerInput>.Continuation?
    private var tasks: [Task<Void, Never>] = []
    private var settled = "", open = ""
    private var changed = 0.0, loud = 0.0
    private var closing = false, live = false

    public init() {}

    /// `file`: an audio file played in at its own pace instead of the microphone (tests).
    public func start(file: URL? = nil) {
        guard !live else { return }
        live = true
        tasks.append(Task { [weak self] in
            do { try await self?.open(file: file) } catch { self?.stop(error.localizedDescription) }
        })
    }

    public func stop(_ why: String? = nil) {
        guard live else { return }
        live = false
        if engine.isRunning { engine.inputNode.removeTap(onBus: 0); engine.stop() }
        feed?.finish()
        tasks.forEach { $0.cancel() }
        tasks = []
        if let a = analyzer { Task { await a.cancelAndFinishNow() } }
        analyzer = nil
        settled = ""; open = ""
        onLevel?(0)
        onEnd?(why)
    }

    private func open(file: URL?) async throws {
        if file == nil, !(await AVCaptureDevice.requestAccess(for: .audio)) {
            return stop("The microphone is off for this app in Privacy & Security")
        }
        let here = Locale(identifier: "\(Locale.current.language.languageCode?.identifier ?? "en")_\(Locale.current.region?.identifier ?? "US")")
        let usable = await SpeechTranscriber.installedLocales
        guard let locale = usable.first(where: { $0.identifier == here.identifier })
            ?? usable.first(where: { $0.language.languageCode == here.language.languageCode }) else {
            return stop("This Mac has no speech model for your language yet")
        }
        let ears = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults, .fastResults], attributeOptions: [])
        let brain = SpeechAnalyzer(modules: [ears])
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [ears]) else { return stop("No usable audio format") }
        let (stream, feed) = AsyncStream.makeStream(of: AnalyzerInput.self)
        analyzer = brain
        self.feed = feed
        try await brain.prepareToAnalyze(in: format)
        try await brain.start(inputSequence: stream)
        guard live else { return }
        tasks.append(Task { [weak self] in
            do {
                for try await r in ears.results { self?.take(String(r.text.characters), final: r.isFinal) }
            } catch { self?.stop(error.localizedDescription) }
        })
        tasks.append(Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(60))
                await self?.breathe()
            }
        })
        if let file { try await play(file, as: format) } else { try listen(as: format) }
    }

    private func listen(as format: AVAudioFormat) throws {
        let input = engine.inputNode, natural = input.outputFormat(forBus: 0)
        guard natural.sampleRate > 0, let convert = AVAudioConverter(from: natural, to: format), let feed else {
            return stop("No microphone found")
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: natural) { [weak self] b, _ in
            if let out = Self.convert(b, convert, format) { feed.yield(AnalyzerInput(buffer: out)) }
            let level = Self.level(b)
            DispatchQueue.main.async { self?.heard(level) }
        }
        engine.prepare()
        try engine.start()
    }

    private func play(_ url: URL, as format: AVAudioFormat) async throws {
        let f = try AVAudioFile(forReading: url), natural = f.processingFormat
        guard let convert = AVAudioConverter(from: natural, to: format) else { return }
        let size = AVAudioFrameCount(natural.sampleRate / 20)
        while live {
            guard let b = AVAudioPCMBuffer(pcmFormat: natural, frameCapacity: size) else { return }
            if f.framePosition < f.length { try f.read(into: b, frameCount: size) } else {
                b.frameLength = size  // silence after the end, as on a real call
                for c in 0..<Int(natural.channelCount) { memset(b.floatChannelData![c], 0, Int(size) * 4) }
            }
            if let out = Self.convert(b, convert, format) { feed?.yield(AnalyzerInput(buffer: out)) }
            heard(Self.level(b))
            try await Task.sleep(for: .milliseconds(50))
        }
    }

    private func heard(_ level: Double) {
        guard live else { return }
        if level > 0.12 { loud = BuddyModel.now }
        onLevel?(level)
    }

    private func take(_ text: String, final: Bool) {
        if final { settled += text; open = "" } else { open = text }
        changed = BuddyModel.now
        let now = (settled + open).trimmingCharacters(in: .whitespacesAndNewlines)
        if !now.isEmpty { onHeard?(now) }
    }

    /// A pause after words ends a thought.
    private func breathe() async {
        let t = BuddyModel.now
        guard !closing, !(settled + open).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        guard t - changed > 0.45, t - loud > 0.65 || t - changed > 1.6 else { return }
        closing = true
        defer { closing = false }
        if !open.isEmpty {
            try? await analyzer?.finalize(through: nil)
            for _ in 0..<20 where !open.isEmpty { try? await Task.sleep(for: .milliseconds(20)) }
        }
        let text = (settled + open).trimmingCharacters(in: .whitespacesAndNewlines)
        settled = ""; open = ""
        if let i = text.firstIndex(where: { $0.isLetter || $0.isNumber }) { onSaid?(String(text[i...])) }
    }

    nonisolated static func convert(_ b: AVAudioPCMBuffer, _ c: AVAudioConverter, _ format: AVAudioFormat) -> AVAudioPCMBuffer? {
        let room = AVAudioFrameCount(Double(b.frameLength) * format.sampleRate / b.format.sampleRate + 64)
        guard let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: room) else { return nil }
        var fed = false, err: NSError?
        c.convert(to: out, error: &err) { _, status in
            status.pointee = fed ? .noDataNow : .haveData
            defer { fed = true }
            return fed ? nil : b
        }
        return err == nil && out.frameLength > 0 ? out : nil
    }

    /// 0 (silence) to 1 (loud).
    nonisolated static func level(_ b: AVAudioPCMBuffer) -> Double {
        guard let p = b.floatChannelData?[0], b.frameLength > 0 else { return 0 }
        var sum: Float = 0
        for k in 0..<Int(b.frameLength) { sum += p[k] * p[k] }
        let db = 10 * log10(Double(sum) / Double(b.frameLength) + 1e-9)
        return min(1, max(0, (db + 55) / 45))
    }
}
