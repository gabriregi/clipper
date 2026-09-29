"""Render finale con FFmpeg: crop 9:16, caption, loudnorm (PLAN §4b.6, §4b.8).

Il crop è centrale oppure, se il reframe (`processing/reframe.py`, ADR 0017) ha trovato un
volto, centrato sulla sua posizione orizzontale. Usa le espressioni di FFmpeg
(`min(iw,ih*9/16)` ecc.), così non serve interrogare le dimensioni del sorgente da Python
prima di costruire il filtro.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from clipper.settings import load_yaml_config

_CROP_9_16 = (
    "crop="
    "w='min(iw,ih*9/16)':h='min(ih,iw*16/9)':"
    "x='(iw-min(iw,ih*9/16))/2':y='(ih-min(ih,iw*16/9))/2'"
)


def crop_filter(center_x: float | None = None) -> str:
    """Crop 9:16; con `center_x` (frazione 0–1 della larghezza, dal reframe) la finestra si
    centra lì, senza uscire dal frame. Le virgolette proteggono le virgole di `min`/`max`."""
    if center_x is None:
        return _CROP_9_16
    if not 0 <= center_x <= 1:
        raise ValueError("center_x deve stare in [0, 1]")
    return (
        "crop="
        "w='min(iw,ih*9/16)':h='min(ih,iw*16/9)':"
        f"x='max(0,min(iw-ow,{center_x:.4f}*iw-ow/2))':y='(ih-min(ih,iw*16/9))/2'"
    )


@dataclass(frozen=True, slots=True)
class LoudnormConfig:
    integrated: float
    true_peak: float
    lra: float

    def as_filter(self) -> str:
        return f"loudnorm=I={self.integrated}:TP={self.true_peak}:LRA={self.lra}"


@dataclass(frozen=True, slots=True)
class RenderConfig:
    fps: int
    crf: int
    audio_bitrate_k: int
    loudnorm: LoudnormConfig
    encoder: str  # auto | libx264 | h264_nvenc

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> RenderConfig:
        data = load_yaml_config("render", config_dir)
        return cls(
            fps=int(data["fps"]),
            crf=int(data["crf"]),
            audio_bitrate_k=int(data["audio_bitrate_k"]),
            loudnorm=LoudnormConfig(
                integrated=float(data["loudnorm"]["integrated"]),
                true_peak=float(data["loudnorm"]["true_peak"]),
                lra=float(data["loudnorm"]["lra"]),
            ),
            encoder=str(data["encoder"]),
        )


def detect_video_encoder(ffmpeg_bin: str, want: str, timeout_s: float = 10.0) -> str:
    """Risolve `encoder: auto` in `h264_nvenc` se ffmpeg lo supporta, altrimenti `libx264`."""
    if want != "auto":
        return want
    try:
        result = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except (subprocess.SubprocessError, OSError):
        return "libx264"
    return "h264_nvenc" if "h264_nvenc" in result.stdout else "libx264"


def _escape_filter_path(path: Path) -> str:
    """Un percorso dentro un argomento `-vf`: `\\` e `:` sono separatori del filtro."""
    escaped = str(path).replace("\\", "\\\\").replace(":", r"\:")
    return f"'{escaped}'"


def _video_codec_args(encoder: str, crf: int) -> list[str]:
    if encoder == "h264_nvenc":
        # -cq (quality costante) è l'equivalente NVENC di -crf; non verificabile su questa
        # macchina (nessuna GPU NVIDIA): da confermare sulla macchina Windows (ADR 0008).
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", str(crf)]
    return ["-c:v", "libx264", "-crf", str(crf), "-preset", "medium"]


def build_render_args(
    ffmpeg_bin: str,
    source: Path,
    output: Path,
    *,
    start_s: float,
    end_s: float,
    ass_path: Path | None,
    config: RenderConfig,
    encoder: str,
    crop_center_x: float | None = None,
    fonts_dir: Path | None = None,
) -> list[str]:
    """L'argv completo di FFmpeg per una clip: taglio, crop 9:16, caption, loudnorm, encode."""
    if end_s <= start_s:
        raise ValueError("end_s deve essere maggiore di start_s")
    filters = [crop_filter(crop_center_x), "scale=1080:1920"]
    if ass_path is not None:
        subtitles = f"subtitles={_escape_filter_path(ass_path)}"
        if fonts_dir is not None:
            # Font del repo senza installarli nel sistema (ADR 0018); percorso assoluto perché
            # libass non lo risolve rispetto alla cartella corrente su tutte le piattaforme.
            subtitles += f":fontsdir={_escape_filter_path(fonts_dir.resolve())}"
        filters.append(subtitles)
    filters.append(config.loudnorm.as_filter())
    return [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start_s:.3f}",
        "-to",
        f"{end_s:.3f}",
        "-i",
        str(source),
        "-vf",
        ",".join(filters[:-1]),
        "-af",
        filters[-1],
        *_video_codec_args(encoder, config.crf),
        "-pix_fmt",
        "yuv420p",
        "-r",
        str(config.fps),
        "-c:a",
        "aac",
        "-b:a",
        f"{config.audio_bitrate_k}k",
        "-movflags",
        "+faststart",
        str(output),
    ]


def render_clip(
    ffmpeg_bin: str,
    source: Path,
    output: Path,
    *,
    start_s: float,
    end_s: float,
    ass_path: Path | None,
    config: RenderConfig,
    crop_center_x: float | None = None,
    fonts_dir: Path | None = None,
) -> Path:
    encoder = detect_video_encoder(ffmpeg_bin, config.encoder)
    output.parent.mkdir(parents=True, exist_ok=True)
    args = build_render_args(
        ffmpeg_bin,
        source,
        output,
        start_s=start_s,
        end_s=end_s,
        ass_path=ass_path,
        config=config,
        encoder=encoder,
        crop_center_x=crop_center_x,
        fonts_dir=fonts_dir,
    )
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg ha fallito ({result.returncode}): {result.stderr.strip()}")
    return output


_LOUDNORM_JSON = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def measure_integrated_loudness(ffmpeg_bin: str, path: Path, timeout_s: float = 60.0) -> float:
    """LUFS integrati misurati sul file (usato nei test, non nel render stesso)."""
    result = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "loudnorm=print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )
    match = _LOUDNORM_JSON.search(result.stderr)
    if not match:
        raise RuntimeError(f"impossibile leggere la loudness da ffmpeg: {result.stderr[-500:]}")
    return float(json.loads(match.group(0))["input_i"])


def probe_video(ffprobe_bin: str, path: Path, timeout_s: float = 10.0) -> dict[str, str]:
    """Larghezza, altezza, fps e codec video/audio del file, via ffprobe (per i test)."""
    result = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,codec_name",
            "-of",
            "default=noprint_wrappers=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=True,
    )
    info = dict(line.split("=", 1) for line in result.stdout.strip().splitlines() if "=" in line)
    if shutil.which(ffprobe_bin):
        audio = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "default=noprint_wrappers=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=True,
        )
        for line in audio.stdout.strip().splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                info[f"audio_{key}"] = value
    return info
