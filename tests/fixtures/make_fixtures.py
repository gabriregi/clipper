"""Genera le fixture di test in `tests/fixtures/generated/` (PLAN §13.5). Nessun download.

    uv run python tests/fixtures/make_fixtures.py

- `speech.wav` + `speech.txt`: parlato inglese da TTS offline (espeak-ng/espeak su Linux,
  `say` su macOS, SAPI su Windows), 16 kHz mono, per misurare il WER dell'ASR;
- `speech.mp4`: lo stesso audio con video `testsrc2`, per l'estrazione audio;
- `black_silence.mp4`: 3 s di nero e silenzio, per blackdetect/silencedetect;
- `transcript.json`: transcript sintetico con timestamp per parola.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

GENERATED = Path(__file__).resolve().parent / "generated"

# Niente numeri: Whisper li scrive in cifre e il WER misurerebbe la formattazione,
# non il riconoscimento. Almeno 15s di parlato: serve a WP-09/WP-11 per generare un
# candidato reale con la configurazione di default (min_duration_s).
SPEECH_TEXT = (
    "Today we are giving away a huge cash prize to the last person who keeps "
    "their hand on this car. The rules are simple. If you let go, you are out. "
    "Many people started this morning and only a few are still standing. "
    "Nobody expected the challenge to last this long, but the crowd keeps cheering "
    "for whoever is still holding on. Stick around because the ending is amazing."
)
SAMPLE_RATE = 16000


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True)


def _tts_to_file(text: str, raw: Path) -> Path:
    """Sintetizza `text` con il primo TTS offline disponibile; restituisce il file prodotto."""
    for engine in ("espeak-ng", "espeak"):
        if shutil.which(engine):
            out = raw.with_suffix(".wav")
            _run([engine, "-v", "en-us", "-s", "150", "-w", str(out), text])
            return out
    if sys.platform == "darwin" and shutil.which("say"):
        out = raw.with_suffix(".aiff")
        _run(["say", "-v", "Samantha", "-o", str(out), text])
        return out
    if sys.platform == "win32":
        out = raw.with_suffix(".wav")
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"$s.SetOutputToWaveFile('{out}');"
            f"$s.Speak('{text.replace(chr(39), chr(39) * 2)}');$s.Dispose()"
        )
        _run(["powershell", "-NoProfile", "-Command", script])
        return out
    raise RuntimeError("nessun TTS offline: installa espeak-ng (apt/brew/winget)")


def make_speech(ffmpeg: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        produced = _tts_to_file(SPEECH_TEXT, Path(tmp) / "speech")
        _run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(produced), "-ac", "1",
             "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(GENERATED / "speech.wav")]
        )  # fmt: skip
    (GENERATED / "speech.txt").write_text(SPEECH_TEXT + "\n", encoding="utf-8")
    _run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
         "-i", str(GENERATED / "speech.wav"), "-shortest", "-c:v", "libx264", "-preset",
         "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(GENERATED / "speech.mp4")]
    )  # fmt: skip


def make_black_silence(ffmpeg: str) -> None:
    _run(
        [ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:r=30",
         "-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=mono", "-t", "3", "-c:v", "libx264",
         "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
         str(GENERATED / "black_silence.mp4")]
    )  # fmt: skip


def make_transcript() -> None:
    """Parole a ritmo costante (0.4 s ciascuna) sul testo di `SPEECH_TEXT`."""
    words = []
    for i, token in enumerate(SPEECH_TEXT.split()):
        start = round(i * 0.4, 3)
        words.append(
            {"word": token, "start": start, "end": round(start + 0.35, 3), "confidence": 0.95}
        )
    payload = {"source_video_id": "fixture", "language": "en", "words": words}
    (GENERATED / "transcript.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")


def main() -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise SystemExit("ffmpeg non trovato nel PATH")
    GENERATED.mkdir(parents=True, exist_ok=True)
    make_speech(ffmpeg)
    make_black_silence(ffmpeg)
    make_transcript()
    for path in sorted(GENERATED.iterdir()):
        print(f"{path.name:22} {path.stat().st_size:>9} byte")


if __name__ == "__main__":
    main()
