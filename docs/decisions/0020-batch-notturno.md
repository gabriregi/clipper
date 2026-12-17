# ADR 0020 — Batch notturno su una cartella di video propri

Stato: accettato · 2026-09-30

## Contesto
Il creator tiene i propri video in una cartella e vuole che il PC, acceso la notte, ne tiri fuori da solo ~6 clip ciascuno (reframe, momenti migliori, sottotitoli, testi del post), senza Docker, Postgres o Redis: la pipeline completa (WP-04/07) è sovradimensionata per un solo creator su un solo PC.

## Decisioni
- **`clipper batch <cartella>`** lanciato ogni ora dall'Utilità di pianificazione (`scripts/windows/install-batch-task.ps1`, `MultipleInstances=IgnoreNew`). Riusa `process_video` e le opzioni di `clipper process`; config in `config/batch.yaml` (6 clip, 25–35 s).
- **Stato su file** (`<out>/batch_state.json`, scrittura atomica) invece del DB. Un video si identifica per **SHA-256 del contenuto**: rinominarlo o spostarlo non lo fa rifare. L'hash si calcola solo se l'impronta (percorso, dimensione, mtime) non è già nota, per non rileggere ogni ora gigabyte di video.
- **Un video alla volta**, garantito da un lock su file (`<out>/.batch.lock`, creazione atomica). Il lock si considera morto dopo `lock_stale_minutes` senza video finiti. Nessun nuovo video dopo `max_run_minutes` (50): il run finisce prima di quello dell'ora dopo.
- **"File completo"** come nella drop folder (ADR 0013): mtime ferma da `stable_seconds`; estensioni da `config/acquisition.yaml`.
- **Errori**: un video che fallisce non ferma gli altri; si riprova ai run successivi fino a `max_attempts` (3), poi resta "abbandonato" (`--retry-failed` lo rimette in coda). Un video rimasto `running` (crash, riavvio) conta come tentativo fallito. Nessun candidato nei limiti → `no_clips`, definitivo.
- **`require_llm`**: senza Ollama le clip uscirebbero dal solo pre-filtro e senza testi del post. Se Ollama non risponde (o il modello non è scaricato) il run non processa nulla; un video processato senza LLM (Ollama caduto a metà) si riprova.
- Processo unico, non un sottoprocesso per video: più semplice; un crash nativo viene comunque recuperato al run successivo grazie allo stato `running`.

## Non ancora fatto
Coda di pubblicazione e publisher (WP-16/17): il batch produce clip e testi, non pubblica.
