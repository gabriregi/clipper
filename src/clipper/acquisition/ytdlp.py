"""Adapter yt-dlp (PLAN §10): disattivato di default, si abilita SOLO per sorgenti con
`rights_confirmed=true`.

I ToS di YouTube vietano il download fuori dalle funzioni previste (AGENTS.md, "Vietato"):
questo adapter non va mai usato senza l'autorizzazione esplicita del creator, registrata
nella tabella `sources`. `yt-dlp` sta nell'extra opzionale `ytdlp`, non installato di
default: anche un bug nel controllo sotto non basterebbe a farlo scaricare qualcosa, perché
il pacchetto non c'è. Non testato con una chiamata vera (AGENTS.md, "Vietato... usarlo nei
test"): solo il rifiuto per `rights_confirmed=False` è testato.
"""

from __future__ import annotations

from pathlib import Path


class RightsNotConfirmedError(RuntimeError):
    def __init__(self, source_id: str) -> None:
        super().__init__(
            f"sorgente {source_id!r} senza rights_confirmed=true: l'adapter yt-dlp è "
            "disattivato (AGENTS.md, PLAN §10). Confermate i diritti nella tabella `sources` "
            "prima di abilitarlo."
        )
        self.source_id = source_id


def ensure_rights_confirmed(source_id: str, rights_confirmed: bool) -> None:
    if not rights_confirmed:
        raise RightsNotConfirmedError(source_id)


def download_with_ytdlp(
    source_id: str, rights_confirmed: bool, video_url: str, dest_dir: Path
) -> Path:
    ensure_rights_confirmed(source_id, rights_confirmed)
    import yt_dlp  # lazy: extra pesante e rischioso, mai importato se non serve davvero

    dest_dir.mkdir(parents=True, exist_ok=True)
    options = {"outtmpl": str(dest_dir / "%(id)s.%(ext)s"), "quiet": True, "noprogress": True}
    with yt_dlp.YoutubeDL(options) as client:
        info = client.extract_info(video_url, download=True)
        return Path(client.prepare_filename(info))
