# Clipping Pipeline — Piano di automazione (versione gratuita e self-hosted)

Sep 26, 2026 · @Gabriele Regina

**Obiettivo:** una pipeline event-driven che, quando un canale sorgente (MrBeast & co.) pubblica un video, genera, valuta e pubblica clip 9:16 su YouTube Shorts, TikTok e Instagram Reels senza intervento manuale. Il gate umano residuo diventa opzionale e scatta solo sotto una soglia di confidenza.

**Vincolo di questa versione:** costo software 0 €. Tutto ciò che nella versione precedente dipendeva da API a pagamento (OpusClip API, LLM a pagamento, GPU serverless, aggregatori di publishing, VPS a pagamento) è sostituito da un **motore di clipping proprietario** costruito con strumenti open source. Le uniche API esterne rimaste sono quelle **gratuite** delle piattaforme (YouTube Data API, TikTok Content Posting/Display API, Instagram Graph API), che non hanno alternative lecite per pubblicare e misurare.

**Destinatari del documento:** persone e agenti di coding (Codex, Claude Code). La sezione 13 contiene il backlog in work package con criteri di accettazione verificabili; le regole operative per gli agenti sono in `AGENTS.md`.

---

## 1. Architettura

La pipeline è una catena di 7 stadi disaccoppiati da una job queue: ogni stadio legge un job, produce un artifact su object storage e aggiorna lo stato su database. Se uno stadio fallisce, si riprova solo quello, non tutta la catena.

```mermaid
flowchart LR
  A[1. Ingestion<br/>WebSub / RSS] --> B[2. Acquisition<br/>raw footage / drop folder]
  B --> C[3. Processing<br/>motore in casa:<br/>ASR + highlight + reframe]
  C --> D[4. Quality gate<br/>scoring + soglie]
  D -->|score alto| E[5. Metadata<br/>LLM locale: titolo, caption, tag]
  D -->|score medio| H[Review umana<br/>bot Telegram]
  H --> E
  E --> F[6. Distribution<br/>scheduler + API native gratuite]
  F --> G[7. Analytics<br/>metriche per clip]
  G -.feedback.-> C
  G -.feedback.-> E
```

**Principi di design:**

- **Event-driven, non cron-driven:** il trigger è la notifica di nuovo upload, non un controllo ogni ora. Il polling resta solo come fallback.
- **Idempotenza:** ogni job ha una chiave deterministica (`source_video_id + stage + version`), così rieseguire un job non crea duplicati né doppi post.
- **State machine esplicita** per ogni clip: `DISCOVERED → ACQUIRED → CLIPPED → SCORED → APPROVED/IN_REVIEW/REJECTED → SCHEDULED → PUBLISHED → MEASURED`, più `FAILED` da cui si riparte dall'ingresso dello stadio fallito (tabella completa in ADR 0002).
- **Artifact immutabili:** ogni output (transcript JSON, clip MP4, SRT/ASS, metadata JSON) va su storage con path versionato; il DB conserva solo i puntatori.
- **Human-in-the-loop come ramo, non come passaggio obbligatorio:** il gate umano è un'eccezione instradata dal quality gate (sezione 5).
- **Provider sostituibili (nuovo):** LLM, ASR, storage e publisher stanno dietro interfacce. Il default è gratuito e locale; un provider a pagamento si può aggiungere in futuro senza toccare il resto.

## 2. Tre livelli di build

Consiglio l'ibrido: il **motore di clipping è vostro** (Python + FFmpeg + modelli open source), un orchestratore leggero coordina gli stadi. Si parte con una CLI che funziona su un file locale e si aggiunge uno stadio alla volta, così c'è sempre qualcosa in produzione.

**Nota pratica:** con un agente di coding (Claude Code, Codex) il costo di scrivere il motore in casa crolla, perché il lavoro è ben scomponibile (sezione 13). OpusClip, se volete, resta utile solo in F0 come **benchmark manuale** sul piano gratuito: caricate a mano lo stesso video e confrontate le clip che sceglie con quelle del vostro motore. Non va automatizzato (sezione 10).

| Stadio | Low-code (gratuito) | Ibrido (consigliato) | Full-code |
|---|---|---|---|
| Orchestrazione | n8n self-hosted (community edition) | Python + Redis/RQ | Prefect OSS / Temporal + Redis queue |
| Ingestion | nodo RSS di n8n | WebSub → webhook FastAPI | WebSub + YouTube Data API (gratuita, a quota) |
| Clipping | script CLI Python chiamato da n8n | faster-whisper + LLM locale + PySceneDetect | + WhisperX, diarization, segnali audio/video |
| Reframe 9:16 | crop centrale + blur fill (FFmpeg) | MediaPipe face + tracking + smoothing | + active speaker detection (Light-ASD/TalkNet) |
| Caption | SRT bruciato con FFmpeg | ASS karaoke da `brand.yaml` + libass | ASS avanzato / Remotion |
| Scoring | euristiche (loudness, durata) | LLM locale + segnali audio/video | modello vostro addestrato sui dati di performance |
| Metadata | template + LLM locale | LLM locale con JSON schema | LLM con JSON schema + A/B testing |
| Publishing | semi-manuale: pacchetto pronto via Telegram | API native gratuite + fallback semi-manuale | API native (YouTube, TikTok, IG) |
| Analytics | dashboard piattaforme | API analytics gratuite → Postgres | API analytics → warehouse + modello |
| Tempo al primo output | 2–3 giorni | 1–2 settimane | 1–2 mesi |

## 3. Ingestion e acquisition

Il trigger migliore è **WebSub** (PubSubHubbub): YouTube invia un POST Atom al vostro endpoint pochi secondi dopo l'upload. È gratuito, non consuma quota API e ha latenza molto più bassa del polling.

1. **Subscription:** `POST https://pubsubhubbub.appspot.com/subscribe` con `hub.topic=https://www.youtube.com/xml/feeds/videos.xml?channel_id=<ID>`, `hub.callback=<vostro endpoint>`, `hub.mode=subscribe`.
2. **Verification:** l'hub fa un GET con `hub.challenge`; il vostro endpoint deve restituirlo in chiaro con status 200.
3. **Lease renewal:** la subscription scade (`hub.lease_seconds`), quindi serve un job che la rinnovi prima della scadenza, per esempio ogni 4 giorni.
4. **Dedup:** l'hub notifica anche modifiche a titolo o descrizione. Fate upsert su `video_id` e ignorate gli eventi già visti.
5. **Enrichment:** `videos.list` con `part=contentDetails,snippet,liveStreamingDetails` (1 unit, API gratuita con API key) per durata (ISO 8601), live o premiere, categoria. Scartate Shorts nativi (< 3 min) e live in corso.
6. **Fallback:** polling del feed RSS pubblico dello stesso URL ogni 15–30 min, per coprire notifiche perse.

**Endpoint pubblico senza pagare:** se il server è a casa o dietro NAT, esponete la FastAPI con **Cloudflare Tunnel** (gratuito): niente IP pubblico, niente porte aperte, HTTPS incluso.

**Acquisition del file sorgente**, in ordine di preferenza:

- **Raw footage fornito dal programma di clipping** (Vyro, campagne Whop): qualità migliore e nessun problema di diritti. È anche la via gratuita e principale di questa versione.
- **Drop folder (nuovo, sostituisce l'ingestion via URL di OpusClip):** una cartella sorvegliata (locale o bucket) dove finisce il raw footage scaricato dal brief della campagna; un watcher crea il job `ACQUIRED` appena il file è completo (dimensione stabile per N secondi + checksum). Un file è completo quando resta invariato per `stable_seconds` (mtime, non un confronto di dimensione tra due poll); dichiarata per sorgente in `sources.footage_source` come `dropfolder:<percorso>`.
- **Download diretto con `yt-dlp`:** tecnicamente semplice, ma i ToS di YouTube vietano il download fuori dalle funzioni previste. Nel codice è un adapter **disattivato di default**, abilitabile solo per sorgenti con `rights_confirmed=true` nella tabella `sources` (sezione 10). Implementazione in `src/clipper/acquisition/` (`clipper acquisition scan|download-url`, extra opzionale `ytdlp` non installato di default, ADR 0013).

Implementazione in `src/clipper/ingestion/` e `src/clipper/api/` (endpoint `/webhooks/youtube`, comandi `clipper ingestion subscribe|renew|poll-rss`, ADR 0012). Canali sorgente da tenere in una tabella `sources` (channel_id, priorità, campagna associata, regole di filtro, fonte del raw footage), così aggiungere un creator è un insert, non una modifica al codice.

## 4. Processing: il motore di clipping in casa

Il processing trasforma un video lungo in N clip renderizzate con score, transcript e caption. In questa versione **non si delega a nessun servizio**: il motore sostituisce per intero ciò che faceva l'API di OpusClip.

### 4a. Equivalenze con l'API di OpusClip

| Funzione OpusClip API | Sostituto in casa | Modulo |
|---|---|---|
| create project con URL + prompt | job `process_video(source_video_id, prompt)` in coda | `processing/pipeline.py` |
| webhook a fine elaborazione | evento interno: il worker aggiorna lo stato e accoda lo stadio successivo | `queue/` |
| clip con `score`, `hook_score`, `coherence_score`, `trend_score` | sotto-score LLM + audio + visual, stessi nomi di campo | `processing/scoring/` |
| brand template | `config/brand.yaml` (font, colori, posizione caption, watermark) | `processing/captions.py` |
| limiti (30 req/min, 4 progetti concorrenti, 15 h/mese) | nessun limite esterno: la concorrenza la decide la vostra CPU (`MAX_CONCURRENT_RENDERS`) | `config` |
| progetti eliminati dopo 30 giorni | retention policy vostra sullo storage (sezione 8) | `storage/` |

### 4b. Pipeline del motore

1. **Audio extraction:** `ffmpeg -i src.mp4 -vn -ac 1 -ar 16000 audio.wav`.
2. **ASR con timestamp per parola:** faster-whisper (CTranslate2) con `word_timestamps=True`. Su CPU: `compute_type=int8` e un modello più leggero (`distil-large-v3` o `medium`); su GPU (se ne avete una a casa): `large-v3`, `float16`. Misurate il real-time factor su un video di 10 minuti prima di scegliere il modello. Opzionale: WhisperX per il forced alignment wav2vec2 e diarization con pyannote.audio per sapere chi parla. Output: JSON con `word`, `start`, `end`, `confidence`.
3. **Candidate generation:** sliding window di 25–90 s (`config/candidates.yaml`, ADR 0016) allineata ai confini di frase (mai tagliare a metà parola) e ai cambi scena rilevati con PySceneDetect (`AdaptiveDetector`). Implementazione in `src/clipper/processing/candidates.py` (puro, senza dipendenze video) e `scene_detect.py` (PySceneDetect, extra `vision`); per ogni inizio di frase si generano tutti i tagli di fine ammissibili, non uno solo (ADR 0010).
4. **Highlight scoring multi-segnale, in due passaggi (nuovo, per reggere un LLM locale su CPU):**
   - **Pre-filtro economico** su tutti i candidati: segnali audio e visual qui sotto → si tengono i top-K (es. K=15).
   - **LLM locale** solo sui top-K, con output JSON strutturato: `hook_strength`, `standalone_coherence`, `emotional_peak`, `payoff`, `reason`. Il prompt include esempi di clip che hanno performato bene (few-shot dal vostro storico).
   - **Audio:** picchi di loudness (RMS, LUFS a breve termine con `pyloudnorm`), eventi di risate, urla e applausi con un classificatore audio gratuito (YAMNet o PANNs).
   - **Visual:** motion intensity (optical flow medio con OpenCV su frame campionati), densità di cambi scena.
   - **Score finale** = combinazione pesata dei segnali; i pesi si calibrano poi con i dati reali (sezione 9).
   - **Implementazione (WP-10, ADR 0015):** `src/clipper/processing/scoring/`, pesi e soglie in `config/scoring.yaml`. Pre-filtro con volume RMS dal WAV, ritmo del parlato, enfasi (`!`/`?`) e durata ideale 20–45 s; NMS sui quasi-duplicati prima dei top-K; LLM con schema `ClipJudgement`; i candidati giudicati precedono gli altri. Eventi audio e motion sono rinviati (`SubScores.motion = None`). Un riassunto del video intero (1 chiamata LLM) va a giudice, rifinitura e post, il titolo sul video deve dire di cosa si parla e le clip con coerenza < `selection.min_coherence` (60) non si rendono (ADR 0023). `clipper process` sceglie le clip migliori senza sovrapposizioni (`clip_00` è la migliore), scrive `scores.json` con il perché della scelta e ripiega sul solo pre-filtro se Ollama non risponde (`--no-llm` per forzarlo). Il few-shot dallo storico arriverà con WP-19.
   - **Rifinitura e viralità (ADR 0016):** candidati 25–90 s (ideale 35–75 s); l'LLM dà anche un voto di `virality` (→ `trend_score`, peso più alto) e, per le migliori `refine.top_m` clip, sceglie tra le frasi di una finestra allargata l'inizio che non richiede contesto e la fine con il payoff; la versione rifinita sostituisce l'originale solo se lo score sale. Si rendono solo clip giudicate dall'LLM con score ≥ `selection.min_score` (almeno la migliore), con al più `selection.max_overlap_s` in comune tra loro (ADR 0017); `--min-duration`/`--max-duration` cambiano la durata per un singolo run.
5. **Hook optimization:** i primi 1–3 s decidono la retention. Se il momento migliore è a metà clip, si antepone come cold open (2–3 s) e poi si riparte dall'inizio del segmento.
6. **Reframing 9:16:** face detection (MediaPipe o YOLOv8-face) → tracking (ByteTrack, via libreria `supervision`) → scelta di chi inquadrare → smoothing della traiettoria del crop (filtro di Kalman o EMA) per evitare jitter → crop 1080×1920. Nelle inquadrature larghe senza volti: layout con sfondo sfocato (blur fill).
   - **Implementato (ADR 0017), versione statica:** `processing/reframe.py` con YuNet di OpenCV (modello scaricato al primo uso, `config/reframe.yaml`): volto più grande a 2 fps, crop centrato sulla mediana della x per tutta la clip; senza volti o senza modello, crop centrale. Tracking con smoothing, scelta di chi parla e blur fill restano da fare.
   - **Chi parla, versione CPU:** euristica gratuita = apertura della bocca dai landmark MediaPipe Face Mesh correlata con l'energia audio nella stessa finestra; vince il volto con la correlazione più alta.
   - **Upgrade:** active speaker detection (Light-ASD / TalkNet) quando avete una GPU.
   - **Performance:** detection a 5 fps e interpolazione della traiettoria sui frame intermedi.
7. **Caption:** file ASS generato dai timestamp per parola, effetto karaoke (`\k`), keyword evidenziate, 2–4 parole per riga, stile letto da `brand.yaml`. Tenete il testo fuori dalle safe zone: il 20% inferiore e la colonna destra sono coperti dall'interfaccia di TikTok e Reels. Implementazione in `processing/captions.py`; le safe zone sono margini di stile ASS, non un controllo a posteriori (ADR 0011).
   - **Titolo in sovrimpressione (ADR 0017, 0018):** l'LLM propone `hook_text` nel giudizio; stile `Title` in `brand.yaml` (in alto, sotto le schede delle app, primi 5 s con dissolvenza; di default testo bianco con contorno come il testo nativo delle app, in alternativa su riquadro). Font TikTok Sans (OFL) incluso in `assets/fonts` e passato a libass con `fontsdir`.
8. **Render:** FFmpeg `filter_complex` (crop + scale + `subtitles=` con libass), `libx264` CRF 18–20 (o NVENC se avete una GPU NVIDIA), 30 fps, AAC 192k, `loudnorm` a circa −14 LUFS integrati. Implementazione in `processing/render.py` (`clipper process <file>`, ADR 0011); l'encoder NVENC si sceglie da solo se `ffmpeg -encoders` lo elenca, non ancora verificato su GPU vera.
9. **Livello trasformativo (consigliato):** intro di contesto, commento o testo sovraimpresso. Aumenta il valore aggiunto (utile per il fair use) e riduce il rischio che la piattaforma classifichi la clip come contenuto duplicato.

## 5. Quality gate: eliminare l'intervento manuale

L'umano oggi fa quality control: sceglie le clip, controlla tagli e caption, verifica che titolo e hashtag siano veri. Per arrivare al 100% questo giudizio va trasformato in **check automatici + soglie calibrate sui dati**: non si elimina di colpo, si riduce misurando quanto spesso la macchina è d'accordo con voi.

**Check deterministici** (pass/fail, economici, girano per primi):

- Durata entro i limiti di piattaforma e del target (es. 20–60 s).
- Inizio e fine su confine di frase, senza parole tagliate (dai timestamp ASR).
- Nessun frame nero e nessun silenzio lungo: filtri FFmpeg `blackdetect` e `silencedetect`.
- Volto presente nel crop per almeno l'80% dei frame (dal tracker).
- Caption corrette: WER tra testo sovraimpresso e transcript sotto il 5% (libreria `jiwer`).
- Dedup: perceptual hash (pHash, libreria `imagehash`) dei keyframe + embedding del transcript (sentence-transformers locale, es. `all-MiniLM-L6-v2`) confrontati con le clip già pubblicate, per non ripostare lo stesso momento.
- **Entità nei metadata (nuovo, gratuito e deterministico):** ogni nome proprio in titolo e caption (NER con spaCy) deve comparire nel transcript, con match fuzzy. È la prima difesa contro il caso "Met Famous Messi" e non dipende dalla qualità dell'LLM locale.

**Check semantici con LLM-as-judge** (LLM locale):

- **Factual consistency:** ogni affermazione nel titolo e nella caption deve essere supportata dal transcript. Insieme al check sulle entità, è ciò che avrebbe bloccato il caso "Met Famous Messi".
- **Standalone coherence:** la clip si capisce senza il video completo?
- **Brand safety** e rispetto delle regole della campagna (menzioni obbligatorie, argomenti vietati).

**Routing a tre vie sullo score finale:**

| Score | Azione |
|---|---|
| ≥ soglia alta (es. 90) e tutti i check passati | auto-approve → scheduling |
| tra le soglie (es. 75–90) | review via bot Telegram con bottoni Approva / Scarta / Modifica titolo; dopo un timeout (es. 6 h) si applica l'azione di default | Implementazione in `src/clipper/review_bot/` (`clipper review run`, `clipper review check-timeouts`), ADR 0014.
| < soglia bassa o un check fallito | auto-reject, loggato con il motivo |

**Come si arriva a zero interventi:** ogni decisione umana viene loggata con lo score della macchina. Quando la precision dell'auto-approve (clip approvate dalla macchina che voi avreste approvato) supera il 95% su almeno 200 decisioni, abbassate la soglia alta. Ripetete finché la fascia di review è vuota: a quel punto il gate umano diventa solo un audit a campione settimanale.

## 6. Metadata con LLM locale

Titolo, caption e hashtag si generano con una sola chiamata LLM per clip, con output strutturato (JSON schema), così il risultato è validabile e non va ripulito a mano.

**Provider LLM gratuito:** Ollama in locale con un modello instruct da 7–14B (famiglie Qwen o Llama), usando il parametro `format` con JSON schema per ottenere output strutturato. Default: `qwen3.6:35b-a3b-coding` in `config/llm.yaml` (ADR 0008), con `think: false`, con `num_predict` limitato; la keyword `pattern` non viene inviata a Ollama e si valida lato Pydantic (ADR 0006). Il codice parla con un'interfaccia `LLMProvider`; opzionalmente si possono aggiungere provider con piano gratuito (es. Gemini, Groq), che però hanno limiti di rate e condizioni sull'uso dei dati da leggere prima.

**Input** della chiamata: transcript della clip, titolo del video sorgente, regole della campagna, piattaforma target, 5–10 esempi dei vostri post migliori (few-shot). **Output:**

```json
{
  "hook_text": "testo sovraimpresso nei primi 2 s, max 8 parole",
  "titles": {"youtube": "...", "tiktok": "...", "instagram": "..."},
  "captions": {"youtube": "...", "tiktok": "...", "instagram": "..."},
  "hashtags": {"broad": ["#MrBeast"], "niche": ["#EndChildLabor"]},
  "claims": ["ogni affermazione fattuale usata nei testi"],
  "required_disclosures": ["menzioni o tag richiesti dalla campagna"]
}
```

Il campo `claims` alimenta il check di factual consistency (sezione 5): ogni claim deve trovare riscontro nel transcript.

- **Per piattaforma:** `#Shorts` solo su YouTube; su TikTok testo più corto e colloquiale; su Instagram 3–5 hashtag mirati.
- **Variant generation:** generate 2–3 hook alternativi per clip e ruotateli su account o giorni diversi. È il carburante dell'A/B testing (sezione 9).
- **Validazione:** Pydantic sul JSON, limiti di lunghezza per piattaforma, blocklist di parole e hashtag bannati o shadowbannati. Se la validazione fallisce: fino a 2 retry con l'errore nel prompt, poi auto-reject.
- **Implementazione (WP-15, ADR 0019):** `clipper process` scrive `<clip>.post.json` e `<clip>.post.txt` accanto a ogni clip; le regole (hashtag, `#Shorts`, blocklist, lunghezze, disclosure) sono applicate nel codice dopo l'LLM, config in `config/metadata.yaml`. Few-shot da `examples` in config, 2 ganci alternativi in `hook_variants` (campo nuovo di `ClipMetadata`) e verifica deterministica di claims e numeri sulla trascrizione della clip, con retry (ADR 0021). La lingua dei testi è detta per nome nei prompt e controllata: post in un'altra lingua → retry, titolo sul video in un'altra lingua → scartato (ADR 0022).

## 7. Distribution

Il collo di bottiglia non è tecnico ma di **approvazione delle app**: sia YouTube sia TikTok rendono privati i video caricati da app non verificate. In questa versione non si usano scheduler o aggregatori a pagamento: si usano **solo le API native, che sono gratuite**, e si richiedono gli audit (anch'essi gratuiti) il prima possibile, perché richiedono tempo.

**Finché un audit non è approvato: modalità semi-manuale (nuova).** Per quella piattaforma la pipeline non pubblica: prepara un "pacchetto" (MP4 finale + titolo + caption + hashtag) e lo invia via bot Telegram all'orario dello slot. Voi salvate il video e incollate il testo dall'app: meno di un minuto per clip, nessun costo, nessuna automazione del browser. Il flag è per piattaforma (`publish_mode: api | assisted`) in `config/platforms.yaml`.

**Scheduler:**

- **Slot planner:** ogni account ha N slot al giorno (es. 3–5) negli orari di picco del pubblico target (per MrBeast è soprattutto USA: 17:00–22:00 ET, cioè 23:00–04:00 in Olanda). Le clip approvate riempiono gli slot in ordine di score.
- **Spacing:** minimo 2–3 h tra due post sullo stesso account; mai la stessa clip su più account propri nello stesso giorno.
- **Scheduling nativo quando c'è:** su YouTube si carica con `privacyStatus=private` + `publishAt`, così l'upload avviene subito e la pubblicazione all'orario giusto. Dove non c'è, lo scheduler interno (job ritardato in coda) pubblica all'orario dello slot.
- **Post-publish:** salvate `platform_post_id` e permalink, servono per analytics e per inviare il link alla piattaforma di clipping che vi paga. In modalità semi-manuale il bot vi chiede di incollare il link del post.

| Piattaforma | Endpoint | Auth e requisiti | Limiti (settembre 2026) | Blocco senza audit | Via gratuita prima dell'audit |
|---|---|---|---|---|---|
| YouTube Shorts | `videos.insert` (resumable upload) | OAuth 2.0, scope `youtube.upload`; video verticale ≤ 3 min | bucket dedicato di 100 upload/giorno per progetto Google Cloud; 10.000 unit per le altre chiamate (fonte) | progetti API non verificati: video forzati a privato fino all'audit di compliance | semi-manuale via Telegram |
| TikTok | Content Posting API, Direct Post (`video.publish`) | OAuth, domain/URL verification per `PULL_FROM_URL`; query `creator_info` prima di ogni post | circa 15 post/giorno per creator, condivisi tra tutte le app (fonte) | solo `SELF_ONLY` (privato) e massimo 5 utenti in 24 h finché l'app non passa l'audit | "upload to inbox" (`video.upload`, la bozza arriva nell'app e la pubblicate voi con un tap) oppure semi-manuale; verificate sulla documentazione attuale cosa è concesso alle app non auditate |
| Instagram Reels | Graph API: container `media_type=REELS` → poll `status_code` → `media_publish` | account professional (Business/Creator), permission `instagram_content_publish` con app review; il video va passato come URL pubblico | 50–100 post API in 24 h rolling: leggete il valore reale da `GET /<IG_ID>/content_publishing_limit` (fonte) | senza app review solo account di test/sviluppatore | i vostri account possono avere un ruolo sull'app (admin/tester), quindi la modalità sviluppo può già bastare per postare su di essi; verificate i requisiti attuali |

## 8. Orchestrazione e infrastruttura

Un singolo server con Docker Compose basta fino a qualche centinaio di clip al giorno. La GPU non è obbligatoria: il motore gira su CPU (più lento), e se avete una GPU a casa i worker di ASR e reframe la usano automaticamente.

| Componente | Scelta consigliata (gratuita) | Perché |
|---|---|---|
| Compute | **Oracle Cloud Always Free** (istanza ARM Ampere, fino a 4 OCPU e 24 GB RAM) oppure il vostro PC di casa + Docker Compose. **Scelta attuale: PC Windows con 32 GB, servizi in Docker Desktop, Ollama e Python nativi** (ADR 0003, `docs/SETUP-windows.md`) | costo zero; 24 GB di RAM reggono un LLM 7B quantizzato; verificate i limiti attuali del free tier |
| GPU (opzionale) | GPU di casa, worker dedicato che si collega alla stessa Redis. **Scelta attuale: RTX 5070 da 18 GB** per ASR (`large-v3-turbo`) e Ollama, con fallback automatico su CPU (ADR 0008) | zero costi ricorrenti; la pipeline funziona anche senza |
| Esposizione endpoint | Cloudflare Tunnel | HTTPS gratuito per WebSub e bot, senza IP pubblico |
| Orchestrazione | Python + RQ (fase 1) → Prefect OSS (fase 3) | RQ è minimale; Prefect dà retry, scheduling e osservabilità in Python |
| Queue | Redis + RQ (o Celery) | disaccoppia gli stadi e limita la concorrenza (es. 2 render in parallelo su CPU) |
| LLM | Ollama self-hosted | nessun costo per token; stessa interfaccia per eventuali provider futuri |
| Database | Postgres in Docker (o Supabase free tier) | stato delle clip, decisioni, metriche |
| Object storage | Cloudflare R2 free tier (10 GB, nessun egress) in produzione; MinIO in locale | presigned URL per `PULL_FROM_URL` di TikTok e `video_url` di Instagram; stessa API S3 in dev e prod |
| API interna | FastAPI | endpoint WebSub, eventi interni, callback dei bottoni di review |
| Notifiche e review | bot Telegram | review dal telefono con inline keyboard; alert sugli errori; pacchetti semi-manuali |
| Osservabilità | log JSON strutturati (structlog) + Grafana o Metabase self-hosted (+ Sentry free tier, opzionale) | capire dove si blocca la pipeline senza leggere log a mano |

**Pubblicazione locale (ADR 0024):** come il batch, senza DB né Redis: `clipper publish run` (ogni 15 minuti) tiene una coda su file (`publish_queue.json`) con slot distanziati per piattaforma, al più un post per giro, kill switch su file (`clipper publish kill-switch`) e `DRY_RUN` di default. Primo publisher: Instagram Reels con upload resumable dal PC (`clipper auth instagram`); YouTube e TikTok da fare.

**Batch su cartella (ADR 0020):** per un solo creator sul PC di casa, `clipper batch <cartella>` sostituisce coda e DB: processa solo i video nuovi (stato in `batch_state.json`, video identificati dallo SHA-256), uno alla volta con un lock su file, ogni ora dall'Utilità di pianificazione di Windows (`scripts/windows/`); retry fino a 3 tentativi e niente run senza Ollama. Config in `config/batch.yaml`.

**Retention dello storage (nuovo, per restare nei 10 GB gratuiti):** il raw footage si cancella dopo che tutte le sue clip sono in stato finale; i render MP4 si cancellano 14 giorni dopo la pubblicazione; transcript, metadata e metriche (piccoli) si tengono per sempre, perché sono i dati di training. Regole in `config/storage.yaml`, chiavi `{kind}/{video_id}/{version}/{name}`, comando `clipper storage retention [--apply]` (ADR 0005).

**Data model minimo (Postgres):**

- `sources` (channel_id, priorità, campagna, regole, footage_source, rights_confirmed)
- `source_videos` (video_id, source_id, durata, stato, ingested_at)
- `clips` (clip_id, source_video_id, start_ms, end_ms, score, sub_scores JSONB, check_results JSONB, stato, storage_path)
- `reviews` (clip_id, decisione, machine_score, reviewer, ts)
- `posts` (clip_id, platform, account_id, variant_id, publish_mode, idempotency_key, status, platform_post_id, permalink, scheduled_at, published_at), univoco su `(clip_id, platform, account_id)`
- `metrics` (post_id, ts, views, avg_watch_time, completion_rate, likes, shares, comments)
- `jobs` (idempotency_key, stage, stato, attempts, last_error, updated_at)

Schema effettivo in `src/clipper/db/models.py` e `migrations/` (ADR 0004); `uv run clipper db upgrade` applica le migrazioni.

**Affidabilità:**

- Retry con exponential backoff + jitter sugli errori transitori (429, 5xx); dead-letter queue per i job che falliscono N volte, con alert.
- Rate limiter token-bucket per API (quote YouTube, limiti TikTok e Instagram) e semaforo di concorrenza per i job pesanti (ASR, render, LLM), condivisi tra i worker via Redis. Configurazione in `config/queue.yaml`; implementazione in `src/clipper/queue/` (ADR 0009).
- OAuth token refresh automatico; i refresh token cifrati nel DB, i segreti in `.env` fuori dal repository.
- Idempotency key su ogni publish: prima di postare si controlla `posts` e non si ripubblica mai la stessa `(clip, platform, account)`.
- **Kill switch:** un flag globale che mette in pausa tutti i publish, per quando qualcosa va storto alle 3 di notte. Di default il sistema parte con il kill switch attivo e `DRY_RUN=true`. Il flag vive su Redis (`clipper queue kill-switch on|off|status`) ed è imposto da `GuardedPublisher`, che avvolge ogni `Publisher` (ADR 0009).

## 9. Analytics e feedback loop

Senza feedback loop la pipeline pubblica ma non migliora. Con il loop, ogni clip pubblicata diventa un dato di training per lo scoring, per i metadata e per l'orario di pubblicazione. Tutte le API di analytics usate qui sono gratuite.

**Raccolta:** snapshot delle metriche a T+1 h, 24 h, 72 h e 7 giorni.

- **YouTube:** YouTube Analytics API (`views`, `averageViewDuration`, `averageViewPercentage`, `shares`).
- **TikTok:** Display API `video/query` (`view_count`, `like_count`, `share_count`, `comment_count`); le metriche di retention non sono esposte, quindi su TikTok si ottimizza su view e share.
- **Instagram:** Insights sui Reels (`views`, `reach`, `saved`, `shares`, `ig_reels_avg_watch_time`).
- **Post in modalità semi-manuale:** stesse API, a partire dal link che avete incollato nel bot.

**KPI da ottimizzare (in ordine):** completion rate / average view percentage, share rate (share ÷ view), view a 24 h normalizzate per account (un account grande falsa il confronto grezzo).

**Tre loop di ottimizzazione**, dal più semplice al più avanzato:

1. **Few-shot refresh:** ogni settimana i 10 post migliori entrano come esempi nei prompt di scoring e metadata. Zero ML, effetto immediato.
2. **Multi-armed bandit** (Thompson sampling) su variabili discrete: variante di hook, slot orario, stile caption. Sposta automaticamente il traffico verso ciò che funziona, senza A/B test manuali.
3. **Modello di ranking:** con circa 300–500 clip pubblicate, addestrate un gradient boosting (LightGBM) con feature = sotto-score LLM, segnali audio/video, durata, creator, ora → target = "clip nel quartile superiore a 24 h". Sostituisce la somma pesata della sezione 4 e ricalibra le soglie del quality gate.

**Errore comune:** misurare solo le view. Una clip con tante view e completion bassa insegna al sistema a produrre clickbait che le piattaforme poi penalizzano.

## 10. Compliance e rischi

Automatizzare il 100% amplifica anche gli errori: un problema di diritti o di ToS si replica su centinaia di post prima che ve ne accorgiate. Questa sezione decide se il progetto dura mesi o settimane.

**Diritti sui contenuti:** ripubblicare clip di MrBeast senza permesso è violazione di copyright, e Content ID può rivendicare o bloccare le clip. La strada pulita sono i programmi di clipping ufficiali, dove il creator vi autorizza e vi paga a view:

- MrBeast ha pagato i clipper circa $50 ogni 100.000 view (Complex).
- Vyro, la piattaforma di clipping legata a MrBeast: si postano clip sui propri account e si inviano i link; pagamento riportato intorno a $3 per 1.000 view, senza minimo di follower (OpusClip blog).
- Whop Content Rewards e marketplace simili: campagne di vari creator, ciascuna con regole proprie (Whop).

Le tariffe cambiano per campagna: leggetele nel brief prima di codificarle. Conviene integrare le regole di ogni campagna (hashtag obbligatori, menzioni, durata minima, piattaforme ammesse) come dati nella tabella `sources`, così il quality gate le verifica in automatico.

**ToS delle piattaforme, cose che fanno chiudere gli account:**

- Reti di account identici che postano la stessa clip (spam / inauthentic behavior). Pochi account, contenuto diverso per account.
- Automazione del browser, antidetect browser o bot che simulano un umano per aggirare le API. Usate solo API ufficiali o la modalità semi-manuale.
- **Automazione dell'interfaccia web di servizi terzi, OpusClip incluso** (click ripetuti via script per scaricare clip invece di usare l'API): anche se scaricare a mano le proprie clip è lecito, farlo con un bot di solito viola i termini d'uso del servizio, espone l'account al ban e si rompe a ogni cambio di interfaccia. È il motivo per cui questo piano sostituisce OpusClip con il motore in casa invece di automatizzarne il sito.
- Su YouTube il reused content senza valore aggiunto non è monetizzabile nel Partner Program: è un motivo in più per il livello trasformativo (sezione 4).

**Disclosure:** se una campagna vi paga, il post è contenuto commerciale. Su TikTok la Content Posting API richiede i flag di branded content; in Olanda la Reclamecode richiede di rendere riconoscibile la pubblicità (es. `#ad` o il toggle "paid partnership"). Automatizzatelo nei metadata, non affidatevi alla memoria; in modalità semi-manuale il pacchetto Telegram ricorda esplicitamente di attivare il toggle.

**Licenze del software:** tutte le librerie usate sono open source, ma alcuni pesi di modelli hanno licenze non commerciali o con condizioni (per esempio alcuni modelli di pyannote richiedono di accettare i termini su Hugging Face, e le licenze dei pesi YOLO vanno lette). Prima di usare un modello in produzione, annotate la licenza in `docs/MODELS.md`.

## 11. Roadmap

Cinque fasi, ciascuna con un criterio di uscita misurabile. Si passa alla fase successiva solo quando la precedente gira da sola per una settimana, così c'è sempre qualcosa in produzione mentre imparate. I work package (WP) sono dettagliati nella sezione 13.

```mermaid
flowchart LR
  F0["F0 · giorni 1-3<br/>iscrizione a Vyro/Whop<br/>+ clip a mano + richiesta audit API"] -->|20 clip pubblicate<br/>baseline metriche| F1
  F1["F1 · settimane 1-2<br/>motore base: ASR + candidati<br/>+ LLM locale + render + bot Telegram"] -->|end-to-end con<br/>1 click per clip| F2
  F2["F2 · settimane 3-4<br/>reframe + quality gate + metadata<br/>+ publishing API o semi-manuale"] -->|80% auto-approve<br/>0 errori in 7 giorni| F3
  F3["F3 · mese 2<br/>analytics + bandit<br/>+ Prefect + dashboard"] -->|dashboard KPI<br/>soglie calibrate| F4
  F4["F4 · mese 3+<br/>ranker LightGBM + ASD<br/>+ audit piattaforme completati"] -->|review queue vuota| DONE[100% automatico<br/>+ audit settimanale]
```

**Cosa impara chi costruisce, fase per fase:**

- **F0:** come funziona il business del clipping e quali clip performano davvero. Si inviano subito le richieste di audit a Google, TikTok e Meta (sono gratuite ma lente). OpusClip gratuito usato a mano solo come benchmark. Nessun codice.
- **F1:** FFmpeg, speech recognition, LLM locali con output strutturato, code e worker, database relazionale, bot Telegram. WP-00 → WP-11.
- **F2:** computer vision (detection + tracking), check di qualità, validazione Pydantic, OAuth e API di publishing. WP-12 → WP-17.
- **F3:** orchestrazione in Python, raccolta dati, basi di statistica bayesiana (bandit). WP-18 → WP-20.
- **F4:** machine learning tabellare, active speaker detection. È la fase più affine all'ingegneria: segnali, filtri di Kalman, ottimizzazione. WP-21 → WP-22.

## 12. Costi stimati

Il costo software è zero. Le cifre sono approssimative e i free tier cambiano: verificateli prima di contarci.

| Voce | Fase | Costo indicativo al mese |
|---|---|---|
| Motore di clipping (faster-whisper, PySceneDetect, MediaPipe, FFmpeg, ecc.) | F1+ | 0 € (open source) |
| LLM (Ollama self-hosted) | F1+ | 0 € |
| Compute (Oracle Always Free o PC di casa) | F1+ | 0 € (con il PC di casa: solo elettricità) |
| Cloudflare R2 + Cloudflare Tunnel | F1+ | 0 € entro 10 GB, con la retention della sezione 8 |
| Postgres, Redis, Grafana/Metabase self-hosted | F1+ | 0 € |
| Bot Telegram | F1+ | 0 € |
| API YouTube, TikTok, Instagram (publishing e analytics) | F2+ | 0 € (quote e audit gratuiti) |
| Opzionale: VPS a pagamento, GPU cloud, LLM a pagamento | — | solo se il volume lo giustifica; le interfacce del codice lo permettono senza refactoring |

## 13. Specifica per agenti di coding (Codex / Claude Code)

Questa sezione trasforma il piano in lavoro eseguibile da uno o più agenti in parallelo. Le regole di comportamento sono in `AGENTS.md` alla radice del repository; qui ci sono stack, struttura, contratti e backlog.

### 13.1 Stack fissato

- Python 3.12, gestione dipendenze con `uv`, `pyproject.toml` unico.
- Qualità: `ruff` (lint + format), `mypy --strict` su `src/`, `pytest` + `pytest-asyncio`.
- Servizi locali via `docker-compose.yml`: `postgres:16`, `redis:7`, `minio`, `ollama`, più i servizi applicativi `api` (WP-06) e `bot` (WP-12), dietro il profilo `bot` (vedi ADR 0001). Un `worker` generico che consumi la coda end-to-end non esiste ancora: ogni stadio è per ora una libreria/CLI a sé, non un demone.
- Librerie principali: `fastapi`, `pydantic` v2, `sqlalchemy` 2 + `alembic`, `rq`, `boto3`, `structlog`, `httpx`, `faster-whisper`, `scenedetect`, `opencv-python-headless`, `mediapipe`, `supervision`, `pyloudnorm`, `jiwer`, `imagehash`, `sentence-transformers`, `spacy`, `python-telegram-bot`, `google-api-python-client`, `lightgbm` (solo F4). FFmpeg di sistema con libass.
- Ogni dipendenza pesante (mediapipe, sentence-transformers, spacy, lightgbm) sta in un extra opzionale di `pyproject.toml` (`[project.optional-dependencies]`), così i test dei moduli leggeri girano senza scaricarla. L'extra lo aggiunge il WP che introduce la dipendenza.

### 13.2 Struttura del repository

```
clipping-pipeline/
├── AGENTS.md                 # regole per gli agenti (CLAUDE.md lo importa)
├── CLAUDE.md
├── docs/
│   ├── PLAN.md               # questo documento
│   ├── MODELS.md             # modelli usati + licenze
│   └── decisions/            # ADR brevi, uno per decisione non banale
├── pyproject.toml
├── docker-compose.yml
├── .env.example
├── config/
│   ├── sources.yaml          # seed della tabella sources
│   ├── brand.yaml            # stile caption, font, colori, watermark
│   ├── platforms.yaml        # publish_mode, slot, limiti per piattaforma/account
│   └── scoring.yaml          # pesi dei segnali e soglie del quality gate
├── migrations/               # alembic
├── src/clipper/
│   ├── contracts/            # modelli Pydantic condivisi + state machine (WP-01)
│   ├── settings.py           # pydantic-settings, legge .env
│   ├── db/                   # modelli SQLAlchemy + repository
│   ├── storage/              # client S3 (R2/MinIO), path versionati, presigned URL
│   ├── queue/                # enqueue idempotente, retry, DLQ, rate limiter, kill switch
│   ├── llm/                  # LLMProvider + OllamaProvider + FakeProvider per test
│   ├── ingestion/            # WebSub, RSS fallback, enrichment
│   ├── acquisition/          # drop folder, raw footage URL, adapter yt-dlp (off)
│   ├── processing/
│   │   ├── audio.py          # estrazione audio, loudness, eventi audio
│   │   ├── asr.py
│   │   ├── candidates.py
│   │   ├── scoring/          # segnali + combinatore
│   │   ├── hook.py
│   │   ├── reframe/          # detect, track, speaker, smoothing, blur fill
│   │   ├── captions.py       # generatore ASS
│   │   ├── render.py         # filter_complex FFmpeg
│   │   └── pipeline.py       # orchestrazione del singolo video
│   ├── quality/              # check deterministici, LLM judge, router
│   ├── metadata/             # prompt, schema, validazione, blocklist
│   ├── review_bot/           # bot Telegram
│   ├── distribution/         # scheduler, youtube.py, tiktok.py, instagram.py, assisted.py
│   ├── analytics/            # collector per piattaforma, KPI
│   ├── learning/             # few-shot refresh, bandit, ranker
│   ├── api/                  # FastAPI app
│   └── cli.py                # `clipper process <file>`, `clipper batch <dir>`, `clipper doctor`, ecc.
└── tests/
    ├── fixtures/             # generate da script (vedi 13.5)
    ├── unit/
    └── integration/          # marcati @pytest.mark.integration, richiedono docker compose
```

### 13.3 Contratti condivisi (WP-01, da fare per primo)

Tutti gli stadi comunicano solo tramite questi modelli. Un agente che deve cambiarli apre un ADR in `docs/decisions/` e aggiorna ogni uso nello stesso change.

```python
# src/clipper/contracts/states.py
class ClipState(StrEnum):
    DISCOVERED = "DISCOVERED"
    ACQUIRED = "ACQUIRED"
    CLIPPED = "CLIPPED"
    SCORED = "SCORED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    IN_REVIEW = "IN_REVIEW"
    SCHEDULED = "SCHEDULED"
    PUBLISHED = "PUBLISHED"
    MEASURED = "MEASURED"
    FAILED = "FAILED"


ALLOWED_TRANSITIONS: dict[ClipState, set[ClipState]]  # transizione illegale -> eccezione


def idempotency_key(source_video_id: str, stage: str, version: str, *extra: str) -> str: ...
```

Modelli minimi: `SourceVideo`, `Transcript` (lista di `Word{word,start,end,confidence}`), `Candidate{start_ms,end_ms,text}`, `SubScores{hook_score,coherence_score,trend_score,emotional_peak,payoff,audio_peak,motion}`, `ScoredClip`, `CheckResult{name,passed,value,threshold,detail}`, `ClipMetadata` (schema della sezione 6), `PublishRequest`, `PublishResult`, `MetricSnapshot`.

Interfacce (Protocol):

```python
class LLMProvider(Protocol):
    def generate_json(
        self, system: str, user: str, schema: type[ModelT]
    ) -> ModelT: ...  # ModelT: TypeVar(bound=BaseModel)


class ASRProvider(Protocol):
    def transcribe(self, audio_path: Path, language: str | None) -> Transcript: ...


class Storage(Protocol):
    def put(self, local: Path, key: str) -> str: ...
    def get(self, key: str, local: Path) -> Path: ...
    def presigned_url(self, key: str, ttl_s: int) -> str: ...


class Publisher(Protocol):
    platform: Platform  # StrEnum: youtube | tiktok | instagram

    def publish(self, req: PublishRequest) -> PublishResult: ...  # idempotente
```

### 13.4 Backlog in work package

Ogni WP ha un solo proprietario (un agente) alla volta. "Dipende da" indica cosa deve essere già su `main`. I criteri di accettazione sono test che devono passare in CI.

| WP | Fase | Dipende da | Obiettivo | Criteri di accettazione |
|---|---|---|---|---|
| WP-00 Bootstrap | F1 | — | repo, `pyproject`, `docker-compose`, `.env.example`, CI (ruff, mypy, pytest), `clipper doctor` | `docker compose up` avvia i servizi; `clipper doctor` verifica ffmpeg+libass, Postgres, Redis, MinIO, Ollama e stampa un report; CI verde |
| WP-01 Contratti | F1 | WP-00 | modelli e Protocol della 13.3, state machine | test su tutte le transizioni legali e illegali; `idempotency_key` deterministica e stabile tra run |
| WP-02 DB | F1 | WP-01 | schema della sezione 8 + tabella `jobs`, alembic, repository | migrazione up/down su DB vuoto; upsert di `source_videos` idempotente; test di integrazione |
| WP-03 Storage | F1 | WP-01 | client S3 per MinIO/R2, path `/{stage}/{video_id}/{version}/...`, presigned URL, retention | test contro MinIO: put/get/presigned; job di retention cancella solo ciò che la policy consente |
| WP-04 Queue | F1 | WP-01, WP-02 | enqueue idempotente, retry backoff+jitter, DLQ, token bucket e semafori su Redis, kill switch, `DRY_RUN` | stesso job accodato 2 volte → eseguito 1 volta; errore 429 simulato → retry con attese crescenti; dopo N fallimenti → DLQ + alert; kill switch blocca ogni `Publisher.publish` |
| WP-05 LLM | F1 | WP-01 | `OllamaProvider` con JSON schema, `FakeProvider` deterministico, retry con errore di validazione nel prompt | con `FakeProvider` i test non richiedono rete; con Ollama un test di integrazione restituisce un oggetto valido per `ClipMetadata` |
| WP-06 Ingestion | F1 | WP-02, WP-04 | endpoint WebSub (GET challenge, POST Atom), subscribe e lease renewal, RSS fallback, enrichment `videos.list`, filtri | payload Atom di esempio → `source_video` creato una sola volta anche se ricevuto 3 volte; Shorts < 3 min e live scartati; renewal schedulato prima della scadenza |
| WP-07 Acquisition | F1 | WP-03, WP-04 | drop folder watcher, download da URL di raw footage della campagna, adapter yt-dlp disattivato salvo `rights_confirmed` | file scritto a metà non viene preso; file completo → stato `ACQUIRED`; sorgente senza `rights_confirmed` → adapter yt-dlp rifiuta con errore esplicito |
| WP-08 ASR | F1 | WP-01 | estrazione audio, `FasterWhisperProvider` con word timestamps, modello da config | su fixture audio TTS: WER < 15% rispetto al testo sorgente; timestamp monotoni; output serializzato su storage |
| WP-09 Candidati | F1 | WP-08 | finestre 15–60 s su confini di frase e cambi scena | nessun candidato inizia o finisce a metà parola; durate nei limiti; test con transcript sintetico |
| WP-10 Scoring | F1 | WP-05, WP-09 | segnali audio (loudness, eventi), motion, pre-filtro top-K, LLM sui top-K, combinatore con pesi da `scoring.yaml` | con `FakeProvider` ranking deterministico; cambiando i pesi cambia l'ordine atteso; nessuna chiamata LLM oltre K |
| WP-11 Caption + render + hook | F1 | WP-08, WP-09 | generatore ASS karaoke da `brand.yaml`, cold open, render FFmpeg, loudnorm | MP4 1080×1920, 30 fps, AAC; loudness integrata −14 ± 1 LUFS; nessuna caption nelle safe zone (test sulle coordinate ASS); `clipper process <file>` produce clip end-to-end (senza reframe: crop centrale) |
| WP-12 Review bot | F1 | WP-02, WP-04 | bot Telegram: card con anteprima, Approva/Scarta/Modifica titolo, timeout con azione di default, alert errori | callback aggiorna `reviews` e stato clip; timeout applica il default; test con client Telegram finto |
| WP-13 Reframe | F2 | WP-11 | detection a 5 fps, tracking, euristica bocca+audio per chi parla, smoothing EMA/Kalman, blur fill | su fixture con volto: volto nel crop ≥ 80% dei frame; jitter del centro crop sotto soglia configurata; senza volti → blur fill |
| WP-14 Quality gate | F2 | WP-10, WP-11, WP-05 | check deterministici (sezione 5, incluso NER), LLM judge, router a tre vie | ogni check ha test pass e fail; titolo con un nome assente dal transcript → reject; router rispetta le soglie di `scoring.yaml` |
| WP-15 Metadata | F2 | WP-05, WP-14 | prompt con few-shot, schema, limiti per piattaforma, blocklist, varianti di hook, disclosure da regole campagna | output sempre valido o reject dopo 2 retry; `#Shorts` solo su YouTube; disclosure obbligatoria presente quando la campagna la richiede |
| WP-16 Scheduler | F2 | WP-02, WP-04 | slot planner, spacing, nessuna clip duplicata tra account lo stesso giorno | test di proprietà: nessuna coppia di post sullo stesso account a meno di 2 h; ordine per score rispettato |
| WP-17 Publisher | F2 | WP-03, WP-16 | `YouTubePublisher` (resumable, `publishAt`), `TikTokPublisher` (Direct Post o inbox), `InstagramPublisher` (container → poll → publish), `AssistedPublisher` (pacchetto Telegram) | tutti idempotenti su `(clip, platform, account)`; in `DRY_RUN` nessuna chiamata di rete in scrittura; test con HTTP mockato (`respx`); `publish_mode` per piattaforma rispettato |
| WP-18 Analytics | F3 | WP-17 | collector YouTube/TikTok/Instagram, snapshot a 1 h/24 h/72 h/7 g, KPI | snapshot schedulati correttamente; KPI calcolati su dati di esempio con valori attesi |
| WP-19 Learning v1 | F3 | WP-18 | few-shot refresh settimanale, Thompson sampling su hook/slot/stile | bandit converge sul braccio migliore in simulazione; few-shot usa i top 10 per KPI, non per view grezze |
| WP-20 Osservabilità + Prefect | F3 | WP-04 | log strutturati, dashboard, flow Prefect per job periodici | ogni job logga `idempotency_key`, stage, durata, esito; dashboard mostra clip per stato e DLQ |
| WP-21 Ranker | F4 | WP-19 | dataset di feature, LightGBM, sostituzione del combinatore dietro flag | valutazione offline con split temporale; il ranker si attiva solo se batte il combinatore sulla metrica definita |
| WP-22 ASD | F4 | WP-13 | active speaker detection con modello su GPU, fallback all'euristica | su fixture con due volti sceglie chi parla nella maggior parte delle finestre; senza GPU usa l'euristica senza errori |

### 13.5 Fixture di test

Gli agenti non devono scaricare video da internet per i test. Uno script `tests/fixtures/make_fixtures.py` genera:

- audio parlato con un TTS offline (es. `espeak-ng` o Piper) da un testo noto, così il WER è misurabile;
- video sintetici con FFmpeg (`testsrc2`, frame neri, silenzi) per i check deterministici;
- un transcript JSON sintetico per candidati e caption.

Il testo parlato non contiene numeri, perché Whisper li trascrive in cifre e il WER ne risulterebbe falsato (ADR 0007). Le fixture si rigenerano da sole al primo test che le usa.

Per reframe e ASD serve un breve video reale con volti e licenza libera: lo aggiunge a mano il proprietario del repo in `tests/fixtures/faces/` (con la licenza annotata); i test relativi vengono saltati se il file manca.

### 13.6 Ordine di esecuzione per più agenti in parallelo

- **Onda 0 (un agente):** WP-00 → WP-01.
- **Onda 1 (in parallelo):** WP-02, WP-03, WP-05, WP-08.
- **Onda 2 (in parallelo):** WP-04, WP-09, WP-11 (dopo WP-08), WP-06 e WP-07 (dopo WP-04).
- **Onda 3 (in parallelo):** WP-10, WP-12, WP-13. Fine di F1 quando `clipper process` + bot funzionano end-to-end.
- **Onda 4 (in parallelo):** WP-14, WP-16, poi WP-15 e WP-17. Fine di F2.
- **Onda 5:** WP-18, WP-20, poi WP-19. Fine di F3.
- **Onda 6:** WP-21, WP-22.

Ogni WP si chiude con: test verdi, `ruff` e `mypy` puliti, aggiornamento di questo documento se cambia un comportamento, e una riga nel changelog del WP (`docs/decisions/` se è stata presa una decisione).

## Fonti

- YouTube API pricing e quota 2026 — Outstand
- TikTok Content Posting API: private-only until audited — Vorp Labs
- TikTok Content Sharing Guidelines
- Instagram API rate limits — bundle.social
- MrBeast's Vyro — OpusClip blog
- MrBeast pays clippers $50 per 100,000 views — Complex
- Whop Content Rewards
- Strumenti open source: faster-whisper (SYSTRAN), WhisperX, PySceneDetect, MediaPipe, supervision (Roboflow), Ollama, FFmpeg/libass
