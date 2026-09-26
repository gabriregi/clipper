"""Download diretto di raw footage da un URL fornito dalla campagna (PLAN §3).

Non è yt-dlp e non è scraping: è un GET in streaming su un link che il programma di
clipping (Vyro, Whop) fornisce esplicitamente, non un adapter per l'interfaccia di un sito.
"""

from __future__ import annotations

from pathlib import Path

import httpx


def download_raw_footage(
    client: httpx.Client, url: str, dest: Path, chunk_size: int = 1024 * 1024
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with client.stream("GET", url) as response:
        response.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in response.iter_bytes(chunk_size):
                fh.write(chunk)
    return dest
