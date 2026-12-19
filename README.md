# video-translate

Traduce in italiano i sottotitoli di un video YouTube in spagnolo e permette di rivedere il file SRT risultante.

## Contenuto

- `yt_translate_it.py`: scarica i sottotitoli YouTube oppure trascrive l'audio con Whisper, poi traduce in italiano con DeepL.
- `srt_review.py`: revisione del file SRT, con glossario automatico, unione dei segmenti brevi e correzioni manuali (`--fixes`).
- `glossario.json`: correzioni automatiche di nomi propri e termini ricorrenti.
- `correzioni.txt`: correzioni manuali nel formato `vecchio -> nuovo`.
- `dati/`: file di lavoro, cioè SRT originale e revisionati, report e `revisione_manuale.txt`.
- `.gitignore`: esclude ambienti virtuali, cache, audio scaricati e file `.env`.

## Requisiti

- Python 3.12
- ffmpeg installato nel sistema
- Chiave API DeepL, impostata nella variabile d'ambiente `DEEPL_API_KEY`

Installazione delle dipendenze Python:

```bash
pip install youtube-transcript-api yt-dlp faster-whisper deepl numpy huggingface_hub tqdm
```

## Uso

### 1. Traduzione del video

```bash
export DEEPL_API_KEY="la_tua_chiave"
python yt_translate_it.py "https://youtu.be/f9KeDAnp79c"
```

Opzioni principali:

- `--whisper`: salta i sottotitoli YouTube e usa direttamente Whisper.
- `--model`: modello Whisper (`tiny`, `base`, `small`, `medium`, `large-v3`). Default: `small`.
- `-o`: nome del file SRT di output.

Variabile opzionale `YT_COOKIES_BROWSER` (es. `firefox`, `chrome`): usa i cookie del browser se YouTube risponde con errore 403.

### 2. Revisione del file SRT

```bash
python srt_review.py f9KeDAnp79c_it.srt -o f9KeDAnp79c_rev.srt \
    --glossary glossario.json --fixes correzioni.txt --report report.txt
```

Opzioni principali:

- `--glossary`: file JSON con le correzioni automatiche.
- `--fixes`: file con le correzioni manuali.
- `--no-merge`: non unisce i segmenti brevi.
- `--report`: file di testo con il riepilogo delle modifiche.

## Formato del file di correzioni

```
# Commenti e righe vuote sono ignorati
vecchio testo -> nuovo testo
"testo con -> dentro" -> "nuovo testo"
```

Le correzioni sono sostituzioni letterali, sensibili a maiuscole e minuscole, e si applicano dopo l'unione dei segmenti. Il testo da cercare deve quindi corrispondere a quello del file revisionato, come appare in `dati/revisione_manuale.txt`.

## Flusso di lavoro consigliato

1. Traduci il video con `yt_translate_it.py`.
2. Genera il file revisionato con `srt_review.py`, usando glossario e correzioni.
3. Controlla le righe elencate in `dati/revisione_manuale.txt` e aggiungi le correzioni a `correzioni.txt`.
4. Rigenera il file revisionato dall'originale, non dal revisionato, così le correzioni manuali vengono riapplicate a partire dal testo originale.

## Note

- Il glossario agisce su singole parole o espressioni. Le frasi tradotte male vanno corrette con `--fixes`.
- Il download dell'audio di YouTube può violare i termini del servizio: usalo solo per contenuti di cui hai i diritti o per uso personale.
- Le chiavi API non vanno mai committate: il file `.gitignore` esclude `.env`.
