# ADR 0003 — Macchina di produzione Windows (32 GB)

Stato: accettato · 2026-09-26

## Contesto
La pipeline girerà su un PC Windows con 32 GB di RAM (§8, opzione "PC di casa"). Docker Desktop su Windows usa WSL2, con un tetto di memoria condiviso da tutti i container, e non passa la GPU a Ollama in modo semplice.

## Decisioni
- **Ollama nativo su Windows**, non in container: usa GPU e RAM senza passare dal tetto di WSL2. In `docker-compose.yml` il servizio `ollama` è nel profilo `ollama`, quindi opzionale; la CI lo avvia esplicitamente.
- **Codice Python nativo** (uv su Windows); in Docker solo Postgres, Redis e MinIO, che non hanno bisogno di GPU.
- **CI anche su `windows-latest`** per i test unitari; i test di integrazione restano su Linux (i runner Windows non hanno Docker Linux).
- **Portabilità nel codice:** `pathlib` per i path, `encoding="utf-8"` esplicito nei file di testo, `.env` letto come `utf-8-sig` (il Blocco note può aggiungere il BOM), `.gitattributes` con LF.
- **Budget di memoria** e modelli consigliati in `docs/SETUP-windows.md`: LLM 14B Q4 (~10 GB), in alternativa 7–8B.

## Conseguenze
I WP che usano la GPU (WP-08 ASR, WP-13 reframe, WP-22 ASD) devono documentare l'installazione CUDA su Windows e funzionare anche solo su CPU.
