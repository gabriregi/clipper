# ADR 0019 — Testi del post per piattaforma (WP-15)

Stato: accettato · 2026-09-30

## Contesto
Il creator vuole pubblicare in automatico le clip dei propri video: ogni clip deve uscire dalla pipeline già con titolo, caption e hashtag per YouTube, TikTok e Instagram, pronti per il publisher (WP-16/17) o da copiare a mano.

## Decisioni
- **Una chiamata LLM per clip** (schema `PostDraft`, stringhe libere) e **regole nel codice**: hashtag normalizzati, deduplicati senza distinzione di maiuscole, blocklist (`#fyp`, `#viral`, …) applicata in silenzio; `#Shorts` rimosso dall'output del modello e aggiunto solo dove `required_hashtags` lo chiede (YouTube); hashtag scritti nel testo spostati in fondo; lunghezze troncate su confine di parola; disclosure obbligatorie in coda a ogni post. Il risultato è il contratto `ClipMetadata`, invariato.
- **Retry solo per le parole vietate** nel testo (non correggibili senza riscrivere): fino a `max_retries` (2) con l'elenco nel prompt, poi `MetadataRejectedError` e la clip resta senza post. Un LLM irraggiungibile ferma i post ma non il render.
- **Il titolo a schermo** (`hook_text` del giudizio, ADR 0017) è il ripiego per ogni testo vuoto e per i titoli di TikTok/Instagram, che non hanno un campo titolo.
- **Output su file** accanto alla clip: `<clip>.post.json` (per l'automazione) e `<clip>.post.txt` (da leggere); `scores.json` lo indica nel campo `post`.
- **Config in `config/metadata.yaml`**: descrizione del creator e lingua (`auto` = lingua del transcript), call to action (non su YouTube), limiti per piattaforma.

## Non ancora fatto
Esempi few-shot dei post migliori, varianti di hook per l'A/B test (§9) e verifica dei `claims` sul transcript (§5): fatti in ADR 0021.
