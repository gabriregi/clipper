from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from clipper.acquisition.url_download import download_raw_footage

URL = "https://campaign.example.com/raw/ep42.mp4"


@respx.mock
def test_downloads_content_to_dest(tmp_path: Path) -> None:
    respx.get(URL).respond(200, content=b"fake-video-bytes")
    dest = tmp_path / "nested" / "ep42.mp4"
    with httpx.Client() as client:
        result = download_raw_footage(client, URL, dest)
    assert result == dest
    assert dest.read_bytes() == b"fake-video-bytes"


@respx.mock
def test_streams_in_chunks(tmp_path: Path) -> None:
    payload = b"x" * 5000
    respx.get(URL).respond(200, content=payload)
    dest = tmp_path / "ep42.mp4"
    with httpx.Client() as client:
        download_raw_footage(client, URL, dest, chunk_size=1024)
    assert dest.read_bytes() == payload


@respx.mock
def test_raises_on_http_error(tmp_path: Path) -> None:
    respx.get(URL).respond(404)
    with httpx.Client() as client, pytest.raises(httpx.HTTPStatusError):
        download_raw_footage(client, URL, tmp_path / "ep42.mp4")


@respx.mock
def test_does_not_create_the_file_on_http_error(tmp_path: Path) -> None:
    """`raise_for_status` viene prima di aprire `dest`: un errore non lascia un file a metà."""
    respx.get(URL).respond(500)
    dest = tmp_path / "ep42.mp4"
    with httpx.Client() as client, pytest.raises(httpx.HTTPStatusError):
        download_raw_footage(client, URL, dest)
    assert not dest.exists()
