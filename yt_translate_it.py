#!/usr/bin/env python3
"""
Traduce in italiano i sottotitoli di un video YouTube.

Strategia:
1. Prova i sottotitoli YouTube (italiano, spagnolo o inglese, poi traduce in italiano).
2. Se non ci sono, scarica l'audio, lo trascrive in spagnolo con faster-whisper
   e traduce i segmenti in italiano con DeepL.

Requisiti:
    pip install youtube-transcript-api yt-dlp faster-whisper deepl numpy huggingface_hub tqdm
    + ffmpeg installato nel sistema
    + variabile d'ambiente DEEPL_API_KEY (per la strategia Whisper)

Uso:
    python yt_translate_it.py "https://youtu.be/f9KeDAnp79c"
    python yt_translate_it.py "https://youtu.be/f9KeDAnp79c" --whisper
    python yt_translate_it.py "https://youtu.be/f9KeDAnp79c" -o output.srt --model medium
"""
import argparse
import os
import re
import subprocess
import sys
import time
import traceback
from datetime import timedelta

import numpy as np
from huggingface_hub import snapshot_download
from tqdm import tqdm
from youtube_transcript_api import YouTubeTranscriptApi

# Disattiva il thread di monitoraggio di tqdm, causa dell'errore "Set changed size during iteration"
tqdm.monitor_interval = 0


# ---------------------------------------------------------------------------
# Utilità
# ---------------------------------------------------------------------------

def extract_video_id(url_or_id: str) -> str:
    """Estrae l'ID di 11 caratteri da un URL YouTube o accetta direttamente l'ID."""
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url_or_id):
        return url_or_id
    match = re.search(r"(?:v=|youtu\.be/|/embed/|/shorts/)([A-Za-z0-9_-]{11})", url_or_id)
    if match:
        return match.group(1)
    raise ValueError(f"Impossibile estrarre l'ID del video da: {url_or_id}")


def format_timestamp(seconds: float) -> str:
    """Converte secondi in formato SRT: HH:MM:SS,mmm."""
    total_ms = int(timedelta(seconds=seconds).total_seconds() * 1000)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{ms:03}"


def to_srt(segments) -> str:
    """segments: lista di tuple (start, end, text) in secondi."""
    blocks = []
    for i, (start, end, text) in enumerate(segments, start=1):
        text = text.replace("\n", " ").strip()
        blocks.append(f"{i}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n")
    return "\n".join(blocks)


# ---------------------------------------------------------------------------
# Strategia 1: sottotitoli YouTube
# ---------------------------------------------------------------------------

def from_youtube_subtitles(video_id: str):
    """Restituisce segmenti (start, end, text) in italiano dai sottotitoli YouTube."""
    api = YouTubeTranscriptApi()
    transcript_list = api.list(video_id)

    for lang in (["it"], ["es"], ["en"]):
        try:
            transcript = transcript_list.find_transcript(lang)
            break
        except Exception:
            continue
    else:
        transcript = next(iter(transcript_list))  # prima lingua disponibile

    if transcript.language_code != "it":
        if not transcript.is_translatable:
            raise RuntimeError(f"Trascrizione '{transcript.language_code}' non traducibile.")
        print(f"[info] Traduzione YouTube da '{transcript.language_code}' a italiano...")
        transcript = transcript.translate("it")
    else:
        print("[info] Trovata trascrizione italiana originale.")

    return [(s.start, s.start + s.duration, s.text) for s in transcript.fetch()]


# ---------------------------------------------------------------------------
# Strategia 2: Whisper + traduzione
# ---------------------------------------------------------------------------

def download_audio(url: str, out_dir: str) -> str:
    """Scarica l'audio in mp3 con retry e cookie opzionali; riusa il file se esiste già."""
    import yt_dlp

    video_id = extract_video_id(url)
    path = os.path.join(out_dir, f"{video_id}.mp3")
    if os.path.exists(path):
        print(f"[info] Audio già presente, riuso: {path}")
        return path

    opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(out_dir, f"{video_id}.%(ext)s"),
        "quiet": True,
        "retries": 10,
        "fragment_retries": 10,
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
    }

    browser = os.environ.get("YT_COOKIES_BROWSER")
    if browser:
        opts["cookiesfrombrowser"] = (browser,)

    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])

    if not os.path.exists(path):
        raise RuntimeError("Download audio fallito.")
    return path


def load_audio_ffmpeg(path: str) -> np.ndarray:
    """Decodifica l'audio con ffmpeg in PCM mono 16 kHz, senza usare PyAV."""
    cmd = [
        "ffmpeg", "-nostdin", "-loglevel", "error",
        "-i", path,
        "-f", "s16le", "-ac", "1", "-ar", "16000", "-",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


class PercentProgress(tqdm):
    """Stampa la percentuale di avanzamento dei file binari del modello."""

    def update(self, n=1):
        result = super().update(n)
        if self.unit == "B" and self.total:
            pct = self.n / self.total * 100
            print(f"\r[info] Download modello: {pct:5.1f}%", end="", flush=True)
        return result

    def close(self):
        if self.unit == "B" and self.total:
            print()
        super().close()


_WHISPER_CACHE = {}


def get_whisper_model(model_size: str):
    """Restituisce il modello Whisper, caricandolo solo alla prima richiesta."""
    if model_size in _WHISPER_CACHE:
        return _WHISPER_CACHE[model_size]

    from faster_whisper import WhisperModel

    repo_id = f"Systran/faster-whisper-{model_size}"
    print(f"[info] Verifica/download del modello '{model_size}'...")
    local_dir = snapshot_download(repo_id=repo_id, tqdm_class=PercentProgress)

    print("[info] Caricamento del modello in memoria...")
    model = WhisperModel(local_dir, device="auto", compute_type="int8")
    print("[info] Modello pronto.")

    _WHISPER_CACHE[model_size] = model
    return model


def transcribe_spanish(audio_path: str, model_size: str):
    """Trascrive l'audio in spagnolo usando il modello già in memoria."""
    model = get_whisper_model(model_size)
    audio = load_audio_ffmpeg(audio_path)
    segments, _ = model.transcribe(audio, language="es", vad_filter=True)
    return [(s.start, s.end, s.text.strip()) for s in segments]


def translate_segments(segments, source="ES", target="IT"):
    """Traduce i segmenti con DeepL in blocchi da 50 testi per rispettare i limiti dell'API."""
    import deepl

    api_key = os.environ.get("DEEPL_API_KEY")
    if not api_key:
        raise RuntimeError("Imposta la variabile DEEPL_API_KEY con la tua chiave DeepL.")

    client = deepl.DeepLClient(api_key)
    texts = [text for _, _, text in segments]
    batch_size = 50
    total = (len(texts) + batch_size - 1) // batch_size

    translated = []
    for n, i in enumerate(range(0, len(texts), batch_size), start=1):
        batch = texts[i:i + batch_size]
        for attempt in range(3):
            try:
                results = client.translate_text(batch, source_lang=source, target_lang=target)
                break
            except Exception as e:
                if attempt == 2:
                    raise
                print(f"[warn] Blocco {n}/{total} fallito, nuovo tentativo tra 5 s: {e}")
                time.sleep(5)
        # Con una lista di input DeepL restituisce una lista di risultati
        if not isinstance(results, list):
            results = [results]
        translated.extend(r.text for r in results)
        print(f"[info] Tradotti {min(i + batch_size, len(texts))}/{len(texts)} segmenti")

    return [(start, end, new_text or old_text)
            for (start, end, old_text), new_text in zip(segments, translated)]


def from_whisper(url: str, video_id: str, model_size: str):
    """Scarica l'audio (o riusa quello già scaricato), lo trascrive e traduce."""
    cache_dir = "cache"
    os.makedirs(cache_dir, exist_ok=True)
    print("[info] Download dell'audio...")
    audio = download_audio(url, cache_dir)
    spanish = transcribe_spanish(audio, model_size)
    return translate_segments(spanish)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Traduce in italiano i sottotitoli di un video YouTube.")
    parser.add_argument("url", help="URL del video YouTube o ID del video")
    parser.add_argument("-o", "--output", default=None, help="File SRT di output (default: <id>_it.srt)")
    parser.add_argument("--whisper", action="store_true", help="Usa direttamente Whisper, saltando i sottotitoli YouTube")
    parser.add_argument("--model", default="small",
                        help="Modello Whisper: tiny, base, small, medium, large-v3 (default: small)")
    args = parser.parse_args()

    try:
        video_id = extract_video_id(args.url)
        url = f"https://www.youtube.com/watch?v={video_id}"

        segments = None
        if not args.whisper:
            try:
                segments = from_youtube_subtitles(video_id)
            except Exception as e:
                print(f"[info] Sottotitoli YouTube non disponibili ({e}). Passo a Whisper.")

        if segments is None:
            segments = from_whisper(url, video_id, args.model)

    except Exception as e:
        print(f"[errore] {e}", file=sys.stderr)
        traceback.print_exc()
        sys.exit(1)

    output = args.output or f"{video_id}_it.srt"
    with open(output, "w", encoding="utf-8") as f:
        f.write(to_srt(segments))

    print(f"[ok] Sottotitoli italiani salvati in: {output} ({len(segments)} segmenti)")


if __name__ == "__main__":
    main()
