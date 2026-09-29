# ADR 0018 — Font TikTok Sans nel repo e titolo in stile nativo

Stato: accettato · 2026-09-30

## Contesto
Primo render con titolo e reframe sul PC Windows: il reframe centrava bene il volto, ma caption e titolo uscivano in un font di ripiego simile ad Arial, perché "Montserrat ExtraBold" non era installato. Il creator vuole lo stile del testo nativo di TikTok/Reels (bianco, molto pesante, contorno nero), non il riquadro bianco.

## Decisioni
- **TikTok Sans** (TikTok Inc., SIL OFL 1.1, senza Reserved Font Name) al posto di Montserrat: è il font dell'interfaccia di TikTok, quindi il più vicino allo stile nativo.
- **Istanza statica ExtraBold nel repo** (`assets/fonts/TikTokSans-ExtraBold.ttf`, ~200 KB), ricavata con `fontTools.varLib.instancer` dal font variabile di Google Fonts; procedura e licenza in `assets/fonts/licenses/`. Verificato che libass **non** sceglie i pesi di un font variabile (tre nomi diversi davano lo stesso font di ripiego), mentre l'istanza statica viene usata.
- **`fontsdir` nel filtro `subtitles`** (`brand.yaml: fonts_dir`), con percorso assoluto: niente da installare in Windows e stesso risultato su ogni macchina. Nella cartella stanno solo file di font, perché libass prova ad aprire come font ogni file che trova (README e licenza producevano errori): licenza e README sono in `licenses/`. Un test confronta il render con la cartella del repo e con una cartella vuota per assicurarsi che il font venga davvero caricato.
- **Grassetto sintetico spento** (`font.bold: false`): il file è già ExtraBold e l'emboldening di libass lo impasterebbe.
- **Titolo `style: outline` di default:** testo bianco, contorno nero (5 px), ombra semitrasparente, BorderStyle 1. Lo stile a riquadro di ADR 0017 resta come `style: box`. Anche le caption hanno ora ombra e contorno configurabili (`font.shadow`, `font.outline_width`).
