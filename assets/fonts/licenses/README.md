# Font per caption e titoli

`../TikTokSans-ExtraBold.ttf` è un'istanza statica di **TikTok Sans** (Copyright 2024 TikTok Inc.,
[SIL Open Font License 1.1](OFL-TikTokSans.txt), nessun Reserved Font Name), ricavata dal font variabile
pubblicato su Google Fonts (`ofl/tiktoksans/TikTokSans[opsz,slnt,wdth,wght].ttf`) con:

```python
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

font = instantiateVariableFont(
    TTFont("TikTokSans[opsz,slnt,wdth,wght].ttf"),
    {"wght": 800, "opsz": 36, "wdth": 100, "slnt": 0},
    updateFontNames=True,
)
# poi nome famiglia "TikTok Sans ExtraBold", sottofamiglia "Regular" (nameID 1, 2, 4, 6)
```

Serve un file statico perché libass non seleziona i pesi di un font variabile: con il file
originale ricade su un font di sistema (ADR 0018). Il render passa questa cartella a FFmpeg
(`subtitles=...:fontsdir=...`), quindi il font non va installato in Windows.
