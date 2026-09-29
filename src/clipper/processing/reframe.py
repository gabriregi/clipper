"""Reframe 9:16 sul volto, versione statica per clip (PLAN §4b.6, WP-13 parziale, ADR 0017).

Per ogni clip si campionano `sample_fps` frame al secondo, si prende il volto più grande di
ciascun frame e il crop si centra sulla **mediana** della sua posizione orizzontale. Un
centro fisso per clip non ha il jitter di un tracking frame per frame (che resta il resto di
WP-13, con smoothing e blur fill) ed è il caso tipico di un creator che parla in camera.

Il rilevatore è YuNet di OpenCV (`cv2.FaceDetectorYN`, OpenCV arriva con l'extra `vision`),
importato in modo lazy. Il modello ONNX si scarica al primo uso; se manca, se il download
fallisce o se i volti sono troppo pochi, `detect_face_center_x` restituisce None e il render
usa il crop centrale: il reframe può solo migliorare l'inquadratura, mai bloccare la clip.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import structlog

from clipper.settings import load_yaml_config

log = structlog.get_logger(__name__)

# Un file ONNX valido non inizia mai così: è la pagina d'errore (HTML/JSON) di un download
# fallito, che altrimenti verrebbe salvata come "modello".
_NOT_A_MODEL_PREFIXES = (b"<", b"{", b"version https://git-lfs")


@dataclass(frozen=True, slots=True)
class ReframeConfig:
    enabled: bool
    model_url: str
    model_path: Path
    download_timeout_s: float
    sample_fps: float
    detect_width: int
    score_threshold: float
    min_detection_ratio: float

    def __post_init__(self) -> None:
        if self.sample_fps <= 0:
            raise ValueError("reframe.sample_fps deve essere > 0")
        if self.detect_width <= 0:
            raise ValueError("reframe.detect_width deve essere > 0")
        if not 0 <= self.score_threshold <= 1:
            raise ValueError("reframe.score_threshold deve stare in [0, 1]")
        if not 0 < self.min_detection_ratio <= 1:
            raise ValueError("reframe.min_detection_ratio deve stare in (0, 1]")

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> ReframeConfig:
        data = load_yaml_config("reframe", config_dir)
        return cls(
            enabled=bool(data["enabled"]),
            model_url=str(data["model_url"]),
            model_path=Path(str(data["model_path"])).expanduser(),
            download_timeout_s=float(data["download_timeout_s"]),
            sample_fps=float(data["sample_fps"]),
            detect_width=int(data["detect_width"]),
            score_threshold=float(data["score_threshold"]),
            min_detection_ratio=float(data["min_detection_ratio"]),
        )


@dataclass(frozen=True, slots=True)
class Face:
    """Un volto in un frame, in frazioni della larghezza/area del frame (0–1)."""

    center_x: float
    area: float
    score: float


# Un rilevatore prende un frame (array BGR di OpenCV) e restituisce i volti trovati.
FaceDetector = Callable[[Any], list[Face]]


def sample_times(start_s: float, end_s: float, fps: float) -> list[float]:
    """Istanti di campionamento, centrati negli intervalli di 1/fps della clip."""
    step = 1 / fps
    n = max(1, int((end_s - start_s) * fps))
    return [start_s + step * (i + 0.5) for i in range(n) if start_s + step * (i + 0.5) < end_s]


def face_center_x(frames: Sequence[Sequence[Face]], min_detection_ratio: float) -> float | None:
    """Mediana del centro x del volto più grande di ogni frame, se ci sono abbastanza volti."""
    if not frames:
        return None
    centers = [max(faces, key=lambda f: f.area).center_x for faces in frames if faces]
    if len(centers) / len(frames) < min_detection_ratio:
        return None
    return statistics.median(centers)


def ensure_model(config: ReframeConfig, client: httpx.Client | None = None) -> Path | None:
    """Il percorso del modello, scaricandolo se manca; None se non è disponibile."""
    path = config.model_path
    if path.exists() and path.stat().st_size > 0:
        return path
    log.info("reframe_model_download", stage="processing", url=config.model_url)
    try:
        own_client = client is None
        http = client or httpx.Client(timeout=config.download_timeout_s, follow_redirects=True)
        try:
            response = http.get(config.model_url)
            response.raise_for_status()
        finally:
            if own_client:
                http.close()
    except httpx.HTTPError as exc:
        log.warning("reframe_model_unavailable", stage="processing", error=str(exc)[:200])
        return None
    content = response.content
    if not content or content.lstrip().startswith(_NOT_A_MODEL_PREFIXES):
        log.warning("reframe_model_invalid", stage="processing", bytes=len(content))
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(content)
    tmp.replace(path)
    return path


def yunet_detector(model_path: Path, config: ReframeConfig) -> FaceDetector:
    """Rilevatore YuNet: ridimensiona il frame a `detect_width` e restituisce i volti."""
    import cv2

    net = cv2.FaceDetectorYN.create(str(model_path), "", (320, 320), config.score_threshold)

    def detect(frame: Any) -> list[Face]:
        height, width = frame.shape[:2]
        scale = config.detect_width / width
        small = cv2.resize(frame, (config.detect_width, max(1, round(height * scale))))
        net.setInputSize((small.shape[1], small.shape[0]))
        _, rows = net.detect(small)
        if rows is None:
            return []
        sw, sh = small.shape[1], small.shape[0]
        return [
            Face(
                center_x=(float(r[0]) + float(r[2]) / 2) / sw,
                area=float(r[2]) * float(r[3]) / (sw * sh),
                score=float(r[-1]),
            )
            for r in rows
        ]

    return detect


def load_detector(config: ReframeConfig) -> FaceDetector | None:
    """Il rilevatore pronto all'uso, o None (con un warning) se OpenCV o il modello mancano."""
    if not config.enabled:
        return None
    try:
        import cv2  # noqa: F401
    except ImportError:
        log.warning("reframe_opencv_missing", stage="processing", hint="uv sync --all-extras")
        return None
    model = ensure_model(config)
    if model is None:
        return None
    try:
        return yunet_detector(model, config)
    except Exception as exc:  # modello corrotto o OpenCV incompatibile: crop centrale
        log.warning("reframe_model_load_failed", stage="processing", error=str(exc)[:200])
        model.unlink(missing_ok=True)
        return None


def detect_face_center_x(
    video: Path, start_s: float, end_s: float, detector: FaceDetector, config: ReframeConfig
) -> float | None:
    """Centro x del volto (frazione 0–1 della larghezza) nella finestra, o None."""
    import cv2

    capture = cv2.VideoCapture(str(video))
    frames: list[list[Face]] = []
    try:
        for t in sample_times(start_s, end_s, config.sample_fps):
            capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = capture.read()
            if ok:
                frames.append(detector(frame))
    finally:
        capture.release()
    return face_center_x(frames, config.min_detection_ratio)
