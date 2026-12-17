"""`scores.json` accanto alle clip: perché sono state scelte quelle e non altre."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from clipper.processing.scoring.ranking import RankedClip

REPORT_NAME = "scores.json"
TEXT_PREVIEW_CHARS = 240


def _entry(rank: int, item: RankedClip, output: Path | None) -> dict[str, Any]:
    cand = item.candidate
    text = (
        cand.text if len(cand.text) <= TEXT_PREVIEW_CHARS else cand.text[:TEXT_PREVIEW_CHARS] + "…"
    )
    return {
        "rank": rank,
        "output": output.name if output is not None else None,
        "start_s": cand.start_ms / 1000,
        "end_s": cand.end_ms / 1000,
        "duration_s": cand.duration_ms / 1000,
        "score": item.clip.score,
        "judged_by_llm": item.judged,
        "prefilter_score": item.prefilter_score,
        "sub_scores": item.clip.sub_scores.model_dump(exclude_none=True),
        "signals": {k: v for k, v in item.signals.as_dict().items() if v is not None},
        "reason": item.reason,
        "title": item.title,
        "refined_from": (
            [item.refined_from.start_ms / 1000, item.refined_from.end_ms / 1000]
            if item.refined_from is not None
            else None
        ),
        "text": text,
    }


def write_report(
    path: Path,
    ranked: Sequence[RankedClip],
    selected: Sequence[tuple[RankedClip, Path]],
    *,
    llm_used: bool,
    top_n: int,
    crop_centers: Sequence[float | None] | None = None,
    post_files: Sequence[Path | None] | None = None,
    video_context: str = "",
) -> Path:
    """Le clip rese (con il file prodotto e il centro del crop) e i primi `top_n` del ranking.

    `crop_center_x` è la posizione orizzontale (0–1) su cui è centrato il crop 9:16, o None
    se non è stato trovato un volto (crop centrale, ADR 0017)."""
    outputs = {id(item): out for item, out in selected}
    centers = list(crop_centers) if crop_centers is not None else [None] * len(selected)
    posts = list(post_files) if post_files is not None else [None] * len(selected)
    report = {
        "llm_used": llm_used,
        "video_context": video_context or None,
        "candidates": len(ranked),
        "selected": [
            _entry(i, item, out)
            | {"crop_center_x": center, "post": post.name if post is not None else None}
            for i, ((item, out), center, post) in enumerate(
                zip(selected, centers, posts, strict=True), 1
            )
        ],
        "ranking": [
            _entry(i, item, outputs.get(id(item))) for i, item in enumerate(ranked[:top_n], 1)
        ],
    }
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
