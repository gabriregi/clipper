# ADR 0002 — Contratti condivisi e state machine (WP-01)

Stato: accettato · 2026-09-26

## Transizioni (`ALLOWED_TRANSITIONS`)
Catena principale `DISCOVERED → ACQUIRED → CLIPPED → SCORED → {APPROVED | IN_REVIEW | REJECTED}`, `IN_REVIEW → {APPROVED | REJECTED}`, `APPROVED → SCHEDULED → PUBLISHED → MEASURED`. Scelte non ovvie:
- `DISCOVERED → REJECTED`: filtri di ingestion (Shorts < 3 min, live).
- `APPROVED → REJECTED`: metadata non validi dopo 2 retry (PLAN §6).
- `SCHEDULED → APPROVED`: slot annullato (kill switch, ripianificazione) senza passare da FAILED.
- Ogni stato di lavoro può andare in `FAILED`; da `FAILED` si rientra solo negli stati d'ingresso di uno stadio (`RETRY_ENTRY_STATES`), così il DLQ può riaccodare lo stadio fallito.
- `PUBLISHED` non va in `FAILED`: un errore di analytics non annulla un post. `MEASURED` resta tale anche per gli snapshot successivi.
- Nessuna auto-transizione; `REJECTED` e `MEASURED` sono finali.

## `idempotency_key`
`"<stage>:" + sha256(json([source_video_id, stage, version, *extra]))`. JSON evita ambiguità tra componenti che contengono separatori; niente `hash()` di Python (varia con `PYTHONHASHSEED`). Componenti vuote → `ValueError`. La chiave di publish è `(source_video_id, "publish", "1", clip_id, platform, account_id)`: non dipende dalla variante, quindi una clip non esce due volte sullo stesso account.

## Modelli
Immutabili, `extra="forbid"`, datetime timezone-aware. Transcript in secondi (come faster-whisper), clip in ms, score 0–100 (scala delle soglie di §5), sotto-score `None` se non calcolati. Limiti di lunghezza e blocklist restano in config (WP-15). `PublishRequest.dry_run` vale `True` di default.

## Deviazioni dalla §13.3
`LLMProvider.generate_json` è generico (`type[T] -> T`) invece di restituire `BaseModel`, e `Publisher.platform` è `Platform` (una `StrEnum`, quindi compatibile con `str`). Sono restrizioni compatibili che evitano cast nei chiamanti.
