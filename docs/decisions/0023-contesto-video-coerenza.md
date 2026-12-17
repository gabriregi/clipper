# ADR 0023 — Contesto del video intero e soglia di coerenza

Stato: accettato · 2026-09-30

## Contesto
Primo test reale (`test_mio5`, video in cui il creator costruisce una scrivania che ricarica il telefono): "le clip sono scollegate, non si capisce di cosa parla il video". 4 clip su 5 partivano a metà storia ("Can it charge…", "Press it and the desk lights up", "Two hours later"). Il giudice vedeva solo i 26 s del segmento, non sapeva cosa mancasse e dava 70 di coerenza; la coerenza pesava 0,15.

## Decisioni
- **Riassunto del video intero** (`scoring/context.py`): una chiamata LLM per video sull'inizio della trascrizione (`context.max_transcript_chars`, 16000 caratteri), con `subject` e `summary`. Va nel prompt del giudice, della rifinitura dei tagli e dei testi del post, e in `scores.json` (`video_context`). Se fallisce si prosegue senza.
- **Giudice più esplicito sulla coerenza**: chi scorre sa solo quello che dice il segmento più il titolo; 30 o meno se parte da "it"/"the desk" senza dire cos'è.
- **Il titolo sul video deve dire di cosa si parla**, non solo incuriosire ("I built a desk that charges anything" invece di "Charge 3 devices at once?"). È il modo più economico di dare contesto a una clip presa dal mezzo di una storia.
- **Rifinitura**: meglio partire una o due frasi prima, dove si nomina il soggetto.
- **Pesi**: coerenza 0,15 → 0,25 (viralità 0,30 → 0,25, gancio 0,25 → 0,20). **`selection.min_coherence: 60`**: sotto non si rende, anche a costo di avere meno clip per video.
- **Post**: titolo YouTube e prima frase delle caption spiegano la premessa; claims e numeri si verificano su clip + riassunto.

## Limiti
Su video narrativi brevi le clip autosufficienti possono essere poche: meno di 6 per video è il risultato atteso, non un errore. Clip più lunghe (30–60 s) lasciano spazio a premessa e payoff: da provare.
