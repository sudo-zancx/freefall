import AVFoundation
import Foundation
import FreefallClient

/// `freefall-client hear FILE [--tail SECONDS]`: a call from an audio file with
/// no window. Prints what a call prints (`hearing`, `said`, `voice on|off`),
/// each after the second of the file it came at. For measuring recognition.
enum Hear {
    static func run(_ args: Args) {
        guard let path = args.positional.first else { fail("hear needs an audio file") }
        guard #available(macOS 26.0, *) else { fail("hear needs macOS 26") }
        let url = URL(fileURLWithPath: path)
        guard let f = try? AVAudioFile(forReading: url) else { fail("cannot read \(path)") }
        let length = Double(f.length) / f.processingFormat.sampleRate
        let tail = Double(args.options["tail"] ?? "") ?? 5
        DispatchQueue.main.async {
            MainActor.assumeIsolated {
                let v = VoiceCall()
                func out(_ word: String, _ text: String) {
                    let d = (try? JSONSerialization.data(withJSONObject: [text])).map { String(decoding: $0, as: UTF8.self) } ?? "[]"
                    print(String(format: "%.3f", MainActor.assumeIsolated { v.played }), word, d)
                    fflush(stdout)
                }
                v.onHeard = { out("hearing", $0) }
                v.onSaid = { out("said", $0) }
                v.onVoice = { out("voice", $0 ? "on" : "off") }
                v.onEnd = { why in if let why { FileHandle.standardError.write(Data("\(why)\n".utf8)); exit(1) } }
                v.start(file: url)
                Task { @MainActor in
                    while v.played <= length + tail { try? await Task.sleep(for: .milliseconds(100)) }
                    v.stop()
                    exit(0)
                }
            }
        }
        dispatchMain()
    }

    /// `freefall-client voice-model`: fetch Parakeet once (Hugging Face, ~480 MB).
    static func fetchModel() {
        if Parakeet.installed { print("Parakeet is already here: \(Parakeet.folder.path)"); exit(0) }
        print("Fetching Parakeet TDT 0.6B v3 (about 480 MB) into \(Parakeet.folder.path)")
        Task {
            do {
                _ = try await Parakeet.fetch()
                print(Parakeet.installed ? "Done." : "Fetched, but it is not complete; run it again.")
                exit(Parakeet.installed ? 0 : 1)
            } catch {
                FileHandle.standardError.write(Data("Could not fetch it: \(error.localizedDescription)\n".utf8))
                exit(1)
            }
        }
        dispatchMain()
    }
}
