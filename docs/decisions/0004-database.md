# ADR 0004 — Schema Postgres e repository (WP-02)

Stato: accettato · 2026-09-26

## Decisioni
- **Stato come `VARCHAR` + vincolo `CHECK`**, non come `ENUM` di Postgres: aggiungere uno stato a `ClipState` richiede solo di ricreare il vincolo in una migrazione, senza `ALTER TYPE`.
- **Transizioni imposte due volte:** le funzioni `transition_*` del repository fanno `SELECT ... FOR UPDATE` e chiamano `transition()`; in più un validatore ORM (`StatefulMixin`) rifiuta qualsiasi assegnazione illegale di `state`, anche su oggetti scaduti dopo un commit. Lo stato iniziale di una riga nuova è libero.
- **Insert idempotenti con `ON CONFLICT DO NOTHING ... RETURNING pk`.** Il test su Postgres ha mostrato che con psycopg `rowcount` non distingue l'insert dal conflitto; `RETURNING` sì, e funziona anche su SQLite.
- **Una notifica ripetuta non sovrascrive il video** (PLAN §3: "ignorate gli eventi già visti"); l'arricchimento successivo (WP-06) aggiornerà i campi esplicitamente.
- **Post riservato prima del publish:** `reserve_post` crea la riga `posts` con `idempotency_key` univoca e vincolo univoco `(clip_id, platform, account_id)`; se esiste già, il publish non si ripete.
- **Colonne aggiunte rispetto al §8:** `posts.idempotency_key/status/permalink/error`, `clips.text`, `source_videos.title/is_live/published_at`, `created_at/updated_at` ovunque.
- **Test:** unitari su SQLite in memoria (stesso codice, dialetto scelto a runtime); di integrazione su Postgres con database temporaneo, giro up/down completo e confronto `compare_metadata` tra modelli e migrazioni.
