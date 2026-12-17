# ADR 0021 — Few-shot, ganci alternativi e verifica dei testi del post (WP-15)

Stato: accettato · 2026-09-30

## Contesto
ADR 0019 lasciava fuori tre pezzi di PLAN §6: esempi dei post migliori nel prompt, 2–3 ganci alternativi per l'A/B test e la verifica dei `claims` sulla trascrizione (§5).

## Decisioni
- **Few-shot da config**: `examples` in `config/metadata.yaml` (al più `max_examples`, 10), ognuno con almeno uno tra titolo YouTube, caption TikTok, caption Instagram. Vanno nel prompt di sistema come esempi di tono e stile, non di contenuto. Con WP-19 li sceglierà lo storico dei KPI.
- **Ganci alternativi nella stessa chiamata**: `PostDraft.hook_variants`, ripuliti nel codice (niente hashtag, al più `max_words` parole, diversi tra loro e dal titolo sul video, al più `count`). **Contratto**: `ClipMetadata.hook_variants: tuple[str, ...] = ()`, retrocompatibile. Finiscono in `.post.json` e `.post.txt`; il video non viene rifatto per ogni gancio.
- **Verifica deterministica, senza un secondo LLM**: un claim è supportato se almeno `min_support` (0,5) delle sue parole di contenuto (≥ 4 lettere, senza stopword it/en, confrontate sulle prime 5 lettere e senza l'ultima nelle parole corte, senza accenti) compare nella trascrizione della clip. Ogni numero scritto in titolo, caption o ganci deve comparire nella trascrizione, in cifre o in lettere (0–12, decine, cento, mille). I problemi, insieme alla blocklist, tornano nel prompt di retry; dopo `max_retries` la clip resta senza post.
- Soglie in `claims` di `config/metadata.yaml`; `enabled: false` spegne la verifica.

## Limiti
La sovrapposizione di parole non capisce le negazioni né le parafrasi: ferma le invenzioni evidenti (nomi, cifre, fonti), non tutte. Un fatto scritto nei testi ma non elencato in `claims` passa, salvo i numeri. Il NER per i nomi propri resta a WP-14.
