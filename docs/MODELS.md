# Modelli e licenze

Ogni modello usato in produzione va annotato qui prima dell'uso (PLAN §10, "Licenze del software").

| Modello | Uso | Fonte | Licenza dei pesi | Note |
|---|---|---|---|---|
| `qwen2.5:14b-instruct` | metadata, scoring LLM (produzione) | Ollama / Qwen | Apache 2.0 | ~9 GB Q4; ADR 0006 |
| `qwen2.5:1.5b-instruct` | test di integrazione in CI | Ollama / Qwen | Apache 2.0 | solo test |
| `distil-large-v3` (faster-whisper) | ASR (produzione, CPU) | Systran/faster-distil-whisper-large-v3 | MIT | solo inglese; ADR 0007 |
| `base.en` (faster-whisper) | test di accuratezza ASR | Systran/faster-whisper-base.en | MIT | solo test |

Verificate la licenza sulla pagina del modello prima di cambiarlo: alcune taglie di Qwen2.5 (3B, 72B) hanno una licenza diversa da Apache 2.0.
