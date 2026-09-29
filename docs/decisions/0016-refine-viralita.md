# ADR 0016 — Clip più lunghe, voto di viralità, rifinitura dei tagli e soglia di qualità

Stato: accettato · 2026-09-30

## Contesto
Primo run reale di WP-10 (talk di ~9 min, 680 candidati, 15 giudicati): il difetto più citato dall'LLM era il **payoff tagliato** ("si interrompe prima di rivelare il risultato"), il secondo gli **inizi che rimandano al contesto** ("Now with…", "We call this…"). La storia migliore del video durava ~50 s e con `max_duration_s: 45` non poteva uscire intera. I video sono del creator stesso: nessun vincolo di diritti sulla durata o sui tagli.

## Decisioni
- **Durate: candidati 25–90 s, ideale 35–75 s** (`candidates.yaml`, `scoring.yaml`). Oltre 60 s una clip rientra nel Creator Rewards di TikTok; oltre 90 s i Reels non si possono promuovere; gli Shorts arrivano a 3 min. `test_config_from_repo` ora verifica solo la coerenza dei limiti: i valori sono una scelta editoriale.
- **`virality` nel giudizio → `SubScores.trend_score`**, con il peso più alto nel combinatore. Nessun cambio ai contratti: il campo esisteva già. Il prompt dà ancore esplicite (curiosità aperta e chiusa, frasi citabili) e penalità (saluti, "iscrivetevi", rimandi a cose dette prima).
- **Rifinitura dei tagli** (`scoring/refine.py`): per le migliori `refine.top_m` clip giudicate l'LLM riceve le frasi numerate di una finestra allargata (`context_before_s`/`context_after_s`) e sceglie frase di inizio e di fine. Il nuovo candidato viene rivalutato e sostituisce l'originale **solo se lo score sale**: la rifinitura non può peggiorare il ranking. I tagli restano su confini di parola. Scelta invalida (indici fuori finestra, durata fuori limiti, output non valido) → si tiene l'originale. Costo: al più 2 chiamate per clip.
- **Perché frasi numerate e non timestamp liberi:** l'LLM sceglie tra opzioni discrete e verificabili; un tempo inventato potrebbe cadere a metà parola o fuori dal video.
- **Soglia `selection.min_score`** (60) applicata solo con l'LLM attivo: meglio meno clip che clip mediocri. Se nessuna la supera si rende comunque la migliore, così `clipper process` produce sempre qualcosa da guardare.
- **Degrado:** se Ollama cade durante la rifinitura si tengono i giudizi già ottenuti (`pipeline._rank`), invece di ripartire dal solo pre-filtro.
- **`scores.json`** riporta `refined_from` (i tagli originali) per le clip rifinite.
