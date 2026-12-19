import AVFoundation
import Foundation
import Speech

/// A call with Freefall: the microphone stays open and everything said comes
/// out as text, recognised on this Mac. Nothing is recorded or sent anywhere.
@available(macOS 26.0, *)
@MainActor
public final class VoiceCall {
    public var onHeard: ((String) -> Void)?  // what is being said, as it is said
    /// A finished thought. After a unit separator each: what else a short one may have been.
    public var onSaid: ((String) -> Void)?
    public var onSound: ((URL) -> Void)?  // the clip of the words onSaid gives next, as a 16 kHz WAV
    public var onVoice: ((Bool) -> Void)?  // somebody starts to speak, and pauses
    public var onLevel: ((Double) -> Void)?
    public var onEnd: ((String?) -> Void)?  // nil, or why it could not go on
    /// Seconds of a played-in file so far (tests): the clock its words are timed by.
    public private(set) var played = 0.0

    private let engine = AVAudioEngine()
    private var tasks: [Task<Void, Never>] = []
    private var locale = Locale(identifier: "en_US"), format: AVAudioFormat?
    private var live = false
    private var recent: [AVAudioPCMBuffer] = []  // the last half second, so a thought keeps its first word
    private var levels: [Double] = [], rising = 0  // how loud the last few seconds were
    private var now: Thought?
    private var spoken: Task<Void, Never>?  // thoughts come out in the order they were said

    /// One thing said, from just before the first sound to the pause after the
    /// last: recognised on its own, so nothing is lost between two of them.
    private final class Thought {
        let feed: AsyncStream<AnalyzerInput>.Continuation
        let text: Task<String, Never>
        var sound: [AVAudioPCMBuffer] = []  // all of it, to be heard again by Parakeet
        var voiced = 0  // how many of those reach the last loud one
        var loud = BuddyModel.now, changed = 0.0, seconds = 0.0

        @MainActor init(locale: Locale, heard: @escaping @MainActor (String) -> Void) {
            let (stream, feed) = AsyncStream.makeStream(of: AnalyzerInput.self)
            self.feed = feed
            text = Task {
                let ears = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults, .fastResults, .alternativeTranscriptions], attributeOptions: [])
                let brain = SpeechAnalyzer(modules: [ears], options: .init(priority: .userInitiated, modelRetention: .processLifetime))
                let read = Task { @MainActor () -> String in
                    var settled = "", open = "", parts: [(String, [String])] = []
                    do {
                        for try await r in ears.results {
                            if r.isFinal {
                                settled += String(r.text.characters); open = ""
                                parts.append((String(r.text.characters), r.alternatives.map { String($0.characters) }))
                            } else { open = String(r.text.characters) }
                            heard(VoiceCall.tidy(settled + open))
                        }
                    } catch {}
                    // A misheard word can sit in any part of the sentence, not just its end.
                    let others = parts.indices.flatMap { i in
                        parts[i].1.dropFirst().map { alt in parts.indices.map { $0 == i ? alt : parts[$0].0 }.joined() + open }
                    }
                    return VoiceCall.withOthers(VoiceCall.tidy(settled + open), others)
                }
                do {
                    // Returns when the sound ends; then everything heard is made final.
                    if let last = try await brain.analyzeSequence(stream) { try await brain.finalizeAndFinish(through: last) } else { await brain.cancelAndFinishNow() }
                } catch { await brain.cancelAndFinishNow() }
                return await read.value
            }
        }

        func end() { feed.finish() }
    }

    /// Quiet after the last word that ends a thought. People stop for half a
    /// second or more in the middle of a request ("open Safari ... and search
    /// for flights"): ended there, the rest was recognised apart, without what
    /// came before, and the request came out in pieces. 0.8 s halved that on the
    /// hearing benchmark at no cost to when work starts, as the companion waits
    /// that long anyway (companion.PAUSE and SOON). Words still come out as said.
    static let pause = 0.8

    static let knobs = ProcessInfo.processInfo.environment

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
        now?.end()
        now = nil; recent = []; levels = []
        tasks.forEach { $0.cancel() }
        tasks = []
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
        let ears = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [], attributeOptions: [])
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [ears]) else { return stop("No usable audio format") }
        self.locale = locale; self.format = format
        let first = SpeechAnalyzer(modules: [ears], options: .init(priority: .userInitiated, modelRetention: .processLifetime))
        try await first.prepareToAnalyze(in: format)  // the model is in memory before the first word
        // Parakeet loads beside the call: the first load compiles a 0.5 GB model for the
        // Neural Engine, and the microphone must not wait for that. Until it is in, Apple's words stand.
        if Self.knobs["FREEFALL_PARAKEET"] != "0" { Task.detached(priority: .utility) { await Parakeet.shared.load() } }
        await first.cancelAndFinishNow()
        guard live else { return }
        if let file { try await play(file, as: format) } else { try listen(as: format) }
    }

    private func listen(as format: AVAudioFormat) throws {
        let input = engine.inputNode, natural = input.outputFormat(forBus: 0)
        guard natural.sampleRate > 0, let convert = AVAudioConverter(from: natural, to: format) else {
            return stop("No microphone found")
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: natural) { [weak self] b, _ in
            let level = Self.level(b), out = Self.convert(b, convert, format)
            DispatchQueue.main.async { self?.take(out, level) }
        }
        engine.prepare()
        try engine.start()
    }

    private func play(_ url: URL, as format: AVAudioFormat) async throws {
        let f = try AVAudioFile(forReading: url), natural = f.processingFormat
        guard let convert = AVAudioConverter(from: natural, to: format) else { return }
        let size = AVAudioFrameCount(natural.sampleRate / 20)
        let began = BuddyModel.now
        played = 0
        while live {
            guard let b = AVAudioPCMBuffer(pcmFormat: natural, frameCapacity: size) else { return }
            if f.framePosition < f.length { try f.read(into: b, frameCount: size) } else {
                b.frameLength = size  // silence after the end, as on a real call
                for c in 0..<Int(natural.channelCount) { memset(b.floatChannelData![c], 0, Int(size) * 4) }
            }
            take(Self.convert(b, convert, format), Self.level(b))
            played += 0.05  // by the clock, so a long file does not fall behind
            try await Task.sleep(for: .seconds(max(0.001, began + played - BuddyModel.now)))
        }
    }

    /// Every piece of sound comes through here. The room's own noise sets what
    /// counts as a voice; a pause after words ends a thought.
    private func take(_ sound: AVAudioPCMBuffer?, _ level: Double) {
        guard live, let sound else { return }
        onLevel?(level)
        let t = BuddyModel.now, long = Double(sound.frameLength) / sound.format.sampleRate
        // The quietest tenth of the last seconds is the room: there are gaps even in quick speech.
        levels.append(level)
        if levels.count > max(20, Int(5 / long)) { levels.removeFirst() }
        let voice = level > max(0.15, levels.sorted()[levels.count / 10]) + 0.1
        if let said = now {
            said.feed.yield(AnalyzerInput(buffer: sound))
            said.sound.append(sound)
            said.seconds += long
            if voice { said.loud = t; said.voiced = said.sound.count }
            let quiet = t - said.loud
            // In a loud room the level never drops: then no new words for a while is the pause.
            let wordless = said.changed > 0 && t - said.changed > 1.1
            if wordless || quiet > Self.pause || said.seconds > 40 { finish(said) }
            return
        }
        recent.append(sound)
        var kept = recent.reduce(0) { $0 + Double($1.frameLength) / $1.format.sampleRate }
        while kept > 0.6, let old = recent.first { kept -= Double(old.frameLength) / old.format.sampleRate; recent.removeFirst() }
        rising = voice ? rising + 1 : 0
        guard rising >= 2 else { return }
        rising = 0
        let said = Thought(locale: locale) { [weak self] text in
            guard let self, !text.isEmpty, self.live else { return }
            self.now?.changed = BuddyModel.now
            self.onHeard?(text)
        }
        recent.forEach { said.feed.yield(AnalyzerInput(buffer: $0)) }
        said.sound = recent
        said.voiced = recent.count
        recent = []
        now = said
        onVoice?(true)
        onHeard?("")  // someone has started to speak
    }

    private func finish(_ said: Thought) {
        said.end()
        now = nil
        onVoice?(false)
        let before = spoken
        spoken = Task { [weak self] in
            await before?.value
            let apple = await said.text.value
            guard apple.contains(where: { $0.isLetter || $0.isNumber }) else { return }  // a noise: Apple heard no words
            var text = apple
            let pcm = Parakeet.samples(VoiceCall.voiced(said))
            // Parakeet hears it again, with the whole thought at once; Apple's words stand if it cannot.
            if VoiceCall.knobs["FREEFALL_PARAKEET"] != "0", let better = await Parakeet.hearWithin(2.0, pcm) {
                let guesses = apple.split(separator: "\u{1F}").map(String.init)
                text = VoiceCall.withOthers(VoiceCall.tidy(better), guesses)
            }
            if let self, self.live {
                if let onSound = self.onSound, let url = VoiceCall.wav(pcm) { onSound(url) }
                self.onSaid?(text)
            }
        }
    }

    /// 16 kHz mono samples as a 16-bit WAV in a private temporary file.
    static func wav(_ pcm: [Float]) -> URL? {
        guard !pcm.isEmpty, pcm.count < 16000 * 120 else { return nil }
        var d = Data()
        func put<T>(_ v: T) { withUnsafeBytes(of: v) { d.append(contentsOf: $0) } }
        let bytes = UInt32(pcm.count * 2)
        d.append(contentsOf: Array("RIFF".utf8)); put(UInt32(36) + bytes); d.append(contentsOf: Array("WAVEfmt ".utf8))
        put(UInt32(16)); put(UInt16(1)); put(UInt16(1)); put(UInt32(16000)); put(UInt32(32000)); put(UInt16(2)); put(UInt16(16))
        d.append(contentsOf: Array("data".utf8)); put(bytes)
        for s in pcm { put(Int16(max(-1, min(1, s)) * 32767).littleEndian) }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("said-\(UUID().uuidString).wav")
        return (try? d.write(to: url, options: [.atomic, .completeFileProtection])) != nil ? url : nil
    }

    /// The thought up to a quarter second after its last loud sound: the pause
    /// after it holds only the room, and a room with voices in it would be heard too.
    private static func voiced(_ said: Thought) -> [AVAudioPCMBuffer] {
        var end = said.voiced, tail = 0.0
        while end < said.sound.count, tail < 0.25 {
            tail += Double(said.sound[end].frameLength) / said.sound[end].format.sampleRate
            end += 1
        }
        return Array(said.sound.prefix(end))
    }

    /// One or two words are easily misheard ("Done" for "Down") and the right one
    /// is often the recogniser's second guess: the guesses go along.
    nonisolated static func withOthers(_ text: String, _ others: [String]) -> String {
        func plain(_ s: String) -> String { s.lowercased().filter { $0.isLetter || $0.isNumber || $0 == " " }.trimmingCharacters(in: .whitespaces) }
        guard text.split(separator: " ").count <= 12 else { return text }
        var known: Set = [plain(text), ""], out = [text]
        for o in others where known.insert(plain(o)).inserted && out.count < 5 { out.append(tidy(o).trimmingCharacters(in: .punctuationCharacters)) }
        return out.joined(separator: "\u{1F}")
    }

    /// Without what is not words: the recogniser writes noise as "-." or "....".
    nonisolated static func tidy(_ text: String) -> String {
        var s = text.replacingOccurrences(of: #"\.{2,}[,]?"#, with: " ", options: .regularExpression)
        s = s.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
        guard let i = s.firstIndex(where: { $0.isLetter || $0.isNumber }) else { return "" }
        return String(s[i...]).trimmingCharacters(in: .whitespacesAndNewlines)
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
