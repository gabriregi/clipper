# ADR 0017 — Reframe statico sul volto, titolo in sovrimpressione, selezione solo tra clip giudicate

Stato: accettato · 2026-09-30

## Contesto
Secondo run reale (intervista di ~8 min, `--max-clips 5`): 4 clip su 5 erano entrate senza giudizio dell'LLM, perché lo score del solo pre-filtro superava `min_score` pur non essendo sulla stessa scala; la seconda clip migliore (87) era stata scartata per 1,9 s di sovrapposizione; 5 dei 15 candidati giudicati erano varianti dello stesso tratto. Richieste del creator: durata scelta per video (~30 s), testa centrata, titolo nei primi 5 s.

## Decisioni
- **`judged_only` in `select_non_overlapping`:** con l'LLM attivo si rendono solo clip giudicate (se nessuna, la migliore del ranking). `selection.max_overlap_s: 3` ammette una coda di frase in comune; `min_gap_s > 0` resta prioritario. `max_overlap_iou` del pre-filtro scende a 0.3 per mandare all'LLM momenti davvero diversi.
- **`--min-duration`/`--max-duration`** per singolo run (`pipeline.with_duration`): limiti duri dei candidati e durata ideale dello scoring diventano lo stesso intervallo, così anche il punteggio premia la durata chiesta.
- **Titolo:** l'LLM propone `hook_text` nello stesso giudizio (nessuna chiamata in più). Stile `Title` in ASS da `brand.yaml`: `Alignment 8` in alto, `BorderStyle 3` (riquadro opaco; verificato che libass lo colora con `OutlineColour`), sotto il ~10% superiore coperto dalle schede delle app. Il file usa `WrapStyle: 2`, quindi gli a capo sono calcolati in Python (`wrap_title`); le emoji (fuori BMP) si tolgono perché il font delle caption di solito non le ha.
- **Reframe statico per clip (WP-13 parziale):** YuNet (`cv2.FaceDetectorYN`, OpenCV già presente con l'extra `vision`), volto più grande per frame a `sample_fps`, crop centrato sulla **mediana** della x. Un centro fisso non ha jitter ed è il caso tipico del creator che parla in camera; tracking con smoothing, scelta di chi parla e blur fill restano il resto di WP-13.
- **Perché YuNet e non MediaPipe/Haar:** OpenCV 5 non include più i cascade di Haar; MediaPipe 1.x non include più i modelli e le versioni vecchie portano `opencv-contrib-python`, in conflitto con `opencv-python` di scenedetect. YuNet è MIT, ~230 KB, CPU.
- **Modello scaricato al primo uso** (`config/reframe.yaml`: `model_url`, `model_path` in `~/.cache/clipper/models`), come i pesi di Whisper: non si committano modelli (AGENTS.md). Una pagina d'errore HTML/JSON o un puntatore LFS non viene salvato come modello.
- **Il reframe non blocca mai il render:** OpenCV assente, modello non scaricabile o corrotto, pochi volti (`min_detection_ratio`) o qualunque errore → crop centrale con un warning. `scores.json` riporta `crop_center_x` (null = centrale) e `title` per ogni clip resa.
- **Non verificato con un volto vero** in questa sessione (download del modello bloccato dall'ambiente): testati crop su video sintetico (la finestra si sposta davvero), lettura dei frame, download/cache del modello con HTTP mockato e pipeline con un rilevatore finto. Da confermare sulla macchina Windows.
