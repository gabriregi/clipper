# ADR 0011 — Caption ASS, render FFmpeg e hook (WP-11)

Stato: accettato · 2026-09-26

## Decisioni
- **Crop centrale via espressioni FFmpeg**, non calcolato in Python: `crop=w='min(iw,ih*9/16)':h='min(ih,iw*16/9)':x=...:y=...` funziona qualunque sia il rapporto d'aspetto del sorgente senza una `ffprobe` preventiva. WP-13 lo sostituirà con il tracking del volto.
- **Colori ASS nel loro formato nativo** (`&HAABBGGRR`) in `config/brand.yaml`, non RGB: evita conversioni sbagliate. Il tag inline `\1c` per evidenziare una parola usa invece `&HBBGGRR&` (senza alfa): `_override_color` converte l'uno nell'altro.
- **Safe zone imposta via margini di stile ASS**, non controllata a posteriori sul render: `MarginV >= bottom_fraction * PlayResY` e `MarginL = MarginR = round(right_fraction * PlayResX)` (testo centrato, mai oltre la colonna destra). Testabile leggendo la riga `Style:` del file generato, senza decodificare video.
- **Pool di candidati non ordinato (WP-10 non c'è ancora; superato da ADR 0015):** `clipper process` renderizza le prime `--max-clips` finestre nell'ordine di `generate_candidates`, non le migliori. È un placeholder onesto, non uno scoring.
- **`hook.py` implementato ma non collegato al render.** La meccanica di cold-open (`plan_cold_open`) è pronta e testata, ma anteporre un frammento già mostrato più avanti nella clip richiederebbe risincronizzare le caption karaoke sulla timeline concatenata — lavoro sensato quando "il momento migliore" sarà un segnale vero (WP-10), non un proxy. Costruire quell'integrazione ora significherebbe rifarla.
- **`opencv-python` per il rilevamento GPU non c'entra qui**; NVENC è solo un secondo codec supportato da `build_render_args` (`-c:v h264_nvenc -cq <crf>`), scelto in automatico se `ffmpeg -encoders` lo elenca (ADR 0008, stessa filosofia auto/fallback dell'ASR). Non verificabile su questa macchina (nessuna GPU NVIDIA): da confermare sulla macchina Windows.
- **`ASRConfig` legge anche `audio.sample_rate`/`audio.channels` da `config/asr.yaml`** (WP-08 li aveva lasciati nel file YAML ma mai letti): `clipper process` non doveva reintrodurre 16000/1 come numeri magici (AGENTS.md).
- **Fixture di parlato allungata a ~20s** (`tests/fixtures/make_fixtures.py`): sotto i 15s configurati (`candidates.yaml`) nessuna finestra rispetta il minimo, e WP-11 doveva testare `clipper process` end-to-end con candidati reali, non con un `Candidate` costruito a mano.
- **Verificato con un render vero:** MP4 1080×1920 30fps H.264/AAC, loudness misurata a −14,25 LUFS (target −14 ±1), `clipper process` produce clip reali dal file di fixture con faster-whisper vero.
