# ADR 0024 — Coda di pubblicazione locale e publisher Instagram (WP-16/17)

Stato: accettato · 2026-09-30

## Contesto
Il creator vuole pubblicare in automatico le clip di `clipper batch` su Instagram, YouTube e TikTok, 10 post al giorno per piattaforma, dal PC di casa, senza Postgres/Redis (come il batch, ADR 0020).

## Decisioni
- **Coda su file** `<clips>/publish_queue.json` (scrittura atomica), una voce per (clip, piattaforma, account) con la stessa chiave di `PublishRequest.idempotency_key`: mai lo stesso post due volte.
- **Slot**: `posts_per_day` orari distribuiti in modo uniforme in `window` (08–23, Europe/Amsterdam); le clip nuove prendono i primi slot liberi alternando i video (prima la migliore di ogni video). Con 10 al giorno: un post ogni 90 minuti.
- **`clipper publish run`** ogni 15 minuti (`scripts/windows/install-publish-task.ps1`): aggiorna la coda e pubblica al più un post per piattaforma per giro. Post in ritardo di più di `max_delay_minutes` (PC spento) → prossimo slot libero, niente raffiche. Errori: retry dopo `retry_delay_minutes` fino a `max_attempts`.
- **Sicurezza**: `GuardedPublisher` e `KillSwitch` riusati così come sono, con il flag su file (`FileFlags`) invece che su Redis. Default invariati: `DRY_RUN=true` simula, kill switch attivo non pubblica. Una voce si segna `publishing` prima della chiamata; se il run muore a metà diventa `verify` e non si ripubblica da sola (meglio un post perso che un doppione pubblico): `clipper publish requeue <id>` dopo aver controllato.
- **Instagram**: Instagram API con login Instagram (`graph.instagram.com`), Reels con **upload resumable** su `rupload.facebook.com`: il video parte dal PC, niente URL pubblico né storage esterno. Token (60 giorni) in `~/.clipper/instagram.json`, fuori dal repo, rinnovato da solo con `refresh_access_token` quando ne mancano meno di 10 giorni. Limite di Meta: 100 post API ogni 24 h.
- **YouTube e TikTok** disattivati in `config/publishing.yaml` finché non hanno un publisher.

## Limiti noti (da verificare sul campo)
Nomi degli header dell'upload resumable (`offset`, `file_size`) e versione della Graph API da confermare col primo post vero. YouTube: video privati finché l'app non supera l'audit di Google, quota di upload giornaliera da verificare. TikTok: con app non verificata al più 5 bozze al giorno e la caption si incolla a mano nell'app.
