"""Acquisition del file sorgente: drop folder, download da URL, adapter yt-dlp (PLAN §3)."""

from clipper.acquisition.dropfolder import (
    DropFolderConfig,
    drop_folder_path,
    file_sha256,
    is_stable,
    list_candidate_files,
    scan_stable_files,
    video_id_for_file,
)
from clipper.acquisition.pipeline import acquire_file, scan_and_acquire_drop_folder
from clipper.acquisition.url_download import download_raw_footage
from clipper.acquisition.ytdlp import (
    RightsNotConfirmedError,
    download_with_ytdlp,
    ensure_rights_confirmed,
)

__all__ = [
    "DropFolderConfig",
    "RightsNotConfirmedError",
    "acquire_file",
    "download_raw_footage",
    "download_with_ytdlp",
    "drop_folder_path",
    "ensure_rights_confirmed",
    "file_sha256",
    "is_stable",
    "list_candidate_files",
    "scan_and_acquire_drop_folder",
    "scan_stable_files",
    "video_id_for_file",
]
