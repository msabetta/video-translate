# video-translate

Translates the subtitles of a Spanish YouTube video into Italian and lets you review the resulting SRT file.

## Contents

- `yt_translate_it.py`: downloads YouTube subtitles or transcribes the audio with Whisper, then translates to Italian with DeepL.
- `srt_review.py`: SRT review, with automatic glossary, merging of short segments and manual corrections (`--fixes`).
- `glossario.json`: automatic corrections for proper names and recurring terms.
- `correzioni.txt`: manual corrections in the format `old -> new`.
- `dati/`: working files, i.e. the original SRT and revised versions, reports and `revisione_manuale.txt`.
- `.gitignore`: excludes virtual environments, cache, downloaded audio and `.env` files.

## Requirements

- Python 3.12
- ffmpeg installed on the system
- DeepL API key, set in the `DEEPL_API_KEY` environment variable

Installing the Python dependencies:

```bash
pip install youtube-transcript-api yt-dlp faster-whisper deepl numpy huggingface_hub tqdm
```

## Usage

### 1. Translating the video

```bash
export DEEPL_API_KEY="your_key"
python yt_translate_it.py "https://youtu.be/f9KeDAnp79c"
```

Main options:

- `--whisper`: skips YouTube subtitles and uses Whisper directly.
- `--model`: Whisper model (`tiny`, `base`, `small`, `medium`, `large-v3`). Default: `small`.
- `-o`: name of the output SRT file.

Optional variable `YT_COOKIES_BROWSER` (e.g. `firefox`, `chrome`): uses the browser's cookies if YouTube returns a 403 error.

### 2. Reviewing the SRT file

```bash
python srt_review.py f9KeDAnp79c_it.srt -o f9KeDAnp79c_rev.srt \
    --glossary glossario.json --fixes correzioni.txt --report report.txt
```

Main options:

- `--glossary`: JSON file with the automatic corrections.
- `--fixes`: file with the manual corrections.
- `--no-merge`: does not merge short segments.
- `--report`: text file with a summary of the changes.

## Format of the corrections file

```
# Comments and blank lines are ignored
old text -> new text
"text containing -> an arrow" -> "new text"
```

Corrections are literal replacements, case-sensitive, and are applied after segments are merged. The text to search for must therefore match the revised file, as it appears in `dati/revisione_manuale.txt`.

## Recommended workflow

1. Translate the video with `yt_translate_it.py`.
2. Generate the revised file with `srt_review.py`, using the glossary and corrections.
3. Check the lines listed in `dati/revisione_manuale.txt` and add the corrections to `correzioni.txt`.
4. Regenerate the revised file from the original, not from the revised one, so the manual corrections are reapplied to the original text.

## Notes

- The glossary works on single words or expressions. Sentences that were mistranslated must be corrected with `--fixes`.
- Downloading audio from YouTube may violate the terms of service: use it only for content you have rights to or for personal use.
- API keys must never be committed: the `.gitignore` file excludes `.env`.
