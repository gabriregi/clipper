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
) -> Path:
    """Le clip rese (con il file prodotto) e i primi `top_n` del ranking completo."""
    outputs = {id(item): out for item, out in selected}
    report = {
        "llm_used": llm_used,
        "candidates": len(ranked),
        "selected": [_entry(i, item, out) for i, (item, out) in enumerate(selected, start=1)],
        "ranking": [
            _entry(i, item, outputs.get(id(item))) for i, item in enumerate(ranked[:top_n], 1)
        ],
    }
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
