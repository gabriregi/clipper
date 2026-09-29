# ADR 0015 — Scoring dei candidati e selezione senza sovrapposizioni (WP-10)

Stato: accettato · 2026-09-29

## Contesto
Fino a WP-11 `clipper process` rendeva le prime `--max-clips` finestre nell'ordine di `generate_candidates` (ADR 0011): tutte partivano dalla prima frase del video e differivano solo per la fine, quindi le clip erano quasi identiche e nessuna era scelta per merito.

## Decisioni
- **Due passaggi (PLAN §4b.4).** Pre-filtro economico su tutti i candidati → top-K → LLM locale solo sui top-K. Con il modello di ADR 0008 ogni giudizio costa ~5–15 s: K=15 tiene lo scoring di un video sotto qualche minuto. `FakeProvider.calls` verifica che non si superino K chiamate.
- **Segnali del pre-filtro senza dipendenze nuove:** volume (RMS per secondo dal WAV già estratto, letto con `wave` della stdlib; percentile alto della clip contro la mediana del video), ritmo del parlato (parole/s rispetto al video), enfasi (frasi chiuse da `!`/`?` al minuto), aderenza alla durata ideale 20–45 s. Tutte le soglie e i pesi in `config/scoring.yaml`.
- **Rinviati:** eventi audio (YAMNet/PANNs) e motion (optical flow) del piano. Richiedono modelli o OpenCV sul video intero; `SubScores.motion` e `trend_score` restano `None`. Il combinatore ignora i sotto-score assenti rinormalizzando i pesi, quindi aggiungerli non cambia l'interfaccia.
- **NMS prima dell'LLM (`max_overlap_iou`).** Il pool contiene decine di finestre con lo stesso inizio: senza scartare i quasi-duplicati i top-K sarebbero 15 varianti dello stesso momento e l'LLM non avrebbe alternative vere da confrontare.
- **Giudicati prima dei non giudicati.** Lo score combinato (LLM + audio) e quello del solo pre-filtro non sono sulla stessa base: un candidato fuori dai top-K non può scavalcarne uno giudicato. A parità di score vince chi inizia prima, così il ranking è un ordine totale e deterministico.
- **Selezione finale greedy senza sovrapposizioni** (`select_non_overlapping`, `selection.min_gap_s`): mai due clip dello stesso momento. `clip_00` è la migliore.
- **Schema del giudizio locale allo scoring** (`ClipJudgement`), non un contratto: verso gli altri stadi escono solo i campi già esistenti di `ScoredClip`/`SubScores`, quindi nessun cambio ai contratti.
- **Degrado, non errore.** In `clipper process` un Ollama irraggiungibile (`LLMUnavailableError`) fa ripiegare sul solo pre-filtro con un warning; un output invalido dopo i retry (`LLMOutputError`) lascia quel candidato senza giudizio. `--no-llm` forza il pre-filtro. Nel worker (WP-04) si potrà invece ritentare il job.
- **`scores.json` accanto alle clip:** sotto-score, segnali e motivazione dell'LLM per le clip rese e per i primi `report.top_n` del ranking. Serve a calibrare i pesi a mano finché non c'è il loop di analytics (PLAN §9).
- **Il modello Whisper si rilascia prima dello scoring** (`del provider` in `process_video`): ASR e LLM condividono la VRAM (ADR 0008).
