# ADR 0005 — Object storage e retention (WP-03)

Stato: accettato · 2026-09-26

## Decisioni
- **Chiavi `{kind}/{video_id}/{version}/{name}`**, dove `kind` è il tipo di artifact (`raw`, `audio`, `transcript`, `candidates`, `render`, `captions`, `metadata`) anziché lo stadio: la retention decide per tipo di artifact, e uno stadio (es. processing) produce più tipi. Segmenti validati (niente `/`, `..`, spazi).
- **Artifact immutabili:** `put` salva lo sha256 nei metadata dell'oggetto. Stessa chiave e stesso contenuto → no-op (i job rieseguiti restano idempotenti); contenuto diverso → `ArtifactConflictError`. Per cambiare output si incrementa `version`.
- **Client boto3 con firma s3v4 e path-style**, compatibile con MinIO e R2. Regione `us-east-1` per MinIO, `auto` per R2 (`S3_REGION`).
- **`list_objects` e `delete` non sono nel Protocol `Storage`**: servono solo alla retention, che dichiara un suo Protocol `RetentionTarget`. Così il contratto di WP-01 non cambia.
- **Retention (PLAN §8)** come funzione pura `select_expired` + fatti letti dal DB: `raw/` si cancella quando tutte le clip del video sono in `raw_release_states` (default REJECTED, PUBLISHED, MEASURED; FAILED no, perché si può riprovare) o il video è stato scartato; `render/` 14 giorni dopo la prima pubblicazione. Chiavi fuori layout e altri tipi non vengono mai toccati. Soglie in `config/storage.yaml`.
- **Render di clip scartate non pubblicate:** oggi restano (la policy non le copre). Se lo spazio diventa un problema, aggiungere una regola esplicita.
- **Test:** unitari con `moto` (S3 in-process); integrazione contro MinIO. `clipper storage retention` è in dry-run senza `--apply`.
