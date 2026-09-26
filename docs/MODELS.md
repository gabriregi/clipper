# Modelli e licenze

Ogni modello usato in produzione va annotato qui prima dell'uso (PLAN §10, "Licenze del software").

| Modello | Uso | Fonte | Licenza dei pesi | Note |
|---|---|---|---|---|
| `qwen3.6:35b-a3b-coding` | metadata, scoring LLM (produzione) | Ollama / Qwen | **da verificare** prima dell'uso in produzione: `ollama show qwen3.6:35b-a3b-coding --license` | MoE ~3B attivi, variante coding; ADR 0008 |
| `qwen2.5:14b-instruct` | alternativa general-purpose per i metadata | Ollama / Qwen | Apache 2.0 | ~9 GB Q4; ADR 0006 |
| `qwen2.5:1.5b-instruct` | test di integrazione in CI | Ollama / Qwen | Apache 2.0 | solo test |
| `large-v3-turbo` (faster-whisper) | ASR (produzione, GPU) | mobiuslabsgmbh/faster-whisper-large-v3-turbo | MIT (pesi Whisper di OpenAI) | multilingue, float16 ~1,6 GB VRAM; ADR 0008 |
| `distil-large-v3` (faster-whisper) | ASR (fallback CPU) | Systran/faster-distil-whisper-large-v3 | MIT | solo inglese; ADR 0007 |
| `base.en` (faster-whisper) | test di accuratezza ASR | Systran/faster-whisper-base.en | MIT | solo test |

Verificate la licenza sulla pagina del modello prima di cambiarlo: alcune taglie di Qwen2.5 (3B, 72B) hanno una licenza diversa da Apache 2.0.
