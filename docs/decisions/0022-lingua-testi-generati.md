# ADR 0022 — Lingua dei testi generati dall'LLM

Stato: accettato · 2026-09-30

## Contesto
Primo test su un video in inglese (`test_mio5`): 1 clip su 5 con titolo sul video e testi del post in italiano, e 3 titoli su 15 candidati giudicati in italiano. I prompt sono in italiano e dicevano solo "nella lingua del transcript" / "(en)": il modello a volte segue la lingua del prompt.

## Decisioni
- **Lingua per nome, in fondo al messaggio utente** del giudizio e dei post ("Scrivi hook_text in English…", "Scrivi tutti i testi … in English"), oltre che nel prompt di sistema. Codice → nome in `clipper.language.LANGUAGE_NAMES`.
- **Controllo deterministico** (`is_other_language`): conteggio di parole funzionali di 7 lingue, nessun modello da scaricare. Segnala solo testi *chiaramente* in un'altra lingua (≥ 2 parole funzionali e più del doppio di quelle della lingua attesa); titoli brevi senza parole funzionali passano sempre.
- **Titolo sul video in lingua sbagliata → scartato** (niente titolo, log `title_wrong_language`): il render viene prima dei post, e nessun titolo è meglio di uno in italiano su un video in inglese.
- **Post in lingua sbagliata → retry** con l'elenco dei testi da riscrivere, come blocklist e claims (ADR 0021).
- Senza titolo sul video, `hook_text` del post ripiega sul titolo YouTube generato invece di un testo fisso in italiano.

## Limiti
Lingue fuori dalle 7 della lista non vengono controllate. Tradurre i prompt in inglese resta un'opzione se il problema persiste.
