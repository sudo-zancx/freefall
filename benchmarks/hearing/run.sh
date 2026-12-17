#!/bin/sh
# Measure Freefall's hearing on spoken requests made with `say` (no microphone).
#   benchmarks/hearing/run.sh RESULT_NAME [AUDIO_DIR]
# Makes the audio once (AUDIO_DIR, default .scratch/hearing/audio), plays every
# variant into `freefall-client hear` in real time, all at once, and scores it.
set -eu
cd "$(dirname "$0")/../.."
name="$1"; audio="${2:-.scratch/hearing/audio}"; out=".scratch/hearing/results/$name"
[ -f "$audio/samantha.wav" ] || python3 benchmarks/hearing/make_audio.py "$audio"
(cd app && swift build -c release --product freefall-client >/dev/null)
mkdir -p "$out"
for w in "$audio"/*.wav; do
  app/.build/release/freefall-client hear "$w" --tail 5 > "$out/$(basename "$w" .wav).txt" &
done
wait
python3 benchmarks/hearing/score.py "$audio" "$out" --show > "$out/score.txt"
tail -8 "$out/score.txt"
