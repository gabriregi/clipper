"""Rilevamento dei cambi scena con PySceneDetect (PLAN §4b.3), per agganciare i candidati.

`scenedetect` è nell'extra `vision` (porta con sé OpenCV) ed è importato solo qui, quando
serve davvero: `generate_candidates` (in `candidates.py`) prende i tagli come semplice lista
di secondi, senza dipendere da questo modulo.
"""

from __future__ import annotations

from pathlib import Path


def detect_scene_cuts(video_path: Path, adaptive_threshold: float | None = None) -> list[float]:
    """Timestamp (in secondi) dei cambi scena, con `AdaptiveDetector` (PLAN §4b.3)."""
    from scenedetect import SceneManager, open_video
    from scenedetect.detectors import AdaptiveDetector

    video = open_video(str(video_path))
    manager = SceneManager()
    kwargs = {} if adaptive_threshold is None else {"adaptive_threshold": adaptive_threshold}
    manager.add_detector(AdaptiveDetector(**kwargs))
    manager.detect_scenes(video)
    # Ogni scena è (inizio, fine); il taglio è l'inizio di ogni scena dopo la prima.
    return [float(start.seconds) for start, _end in manager.get_scene_list()[1:]]
