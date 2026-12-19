#!/usr/bin/env python3
"""
Modulo per la revisione di file SRT tradotti.

Pipeline:
1. Parsing del file SRT
2. Correzioni da glossario (regex, senza distinzione di maiuscole)
3. Unione dei segmenti brevi
4. Correzioni manuali da file (--fixes), applicate al testo dopo l'unione
5. Scrittura del file e report delle modifiche

Formato del file di correzioni (--fixes):
    # commenti e righe vuote sono ignorati
    vecchio testo -> nuovo testo
    "testo con -> dentro" -> "nuovo testo"    (le virgolette opzionali sono rimosse)

Le correzioni sono sostituzioni letterali (case-sensitive) applicate a tutti
i blocchi in cui il testo compare. Il report indica quante volte ciascuna
correzione è stata applicata e segnala quelle che non hanno trovato corrispondenza.

Uso da riga di comando:
    python srt_review.py input.srt -o output.srt --glossary glossario.json --fixes correzioni.txt --report report.txt

Uso come modulo:
    from srt_review import review_srt
    review_srt("in.srt", "out.srt", glossary={"Garacian": "Gracián"}, fixes_path="correzioni.txt")
"""
import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Modello dati
# ---------------------------------------------------------------------------

@dataclass
class Cue:
    index: int
    start: float   # secondi
    end: float     # secondi
    text: str


@dataclass
class Report:
    corrections: list = field(default_factory=list)     # (cue_index, before, after) dal glossario
    merged_groups: int = 0
    cues_in: int = 0
    cues_out: int = 0
    fix_hits: dict = field(default_factory=dict)        # vecchio -> numero di applicazioni
    fixes_unmatched: list = field(default_factory=list) # correzioni senza corrispondenza

    def summary(self) -> str:
        lines = [
            f"Segmenti in ingresso: {self.cues_in}",
            f"Segmenti in uscita:   {self.cues_out}",
            f"Gruppi uniti:         {self.merged_groups}",
            f"Correzioni glossario: {len(self.corrections)}",
        ]
        if self.fix_hits or self.fixes_unmatched:
            total = sum(self.fix_hits.values())
            lines.append(f"Correzioni manuali:   {len(self.fix_hits)} regole, {total} applicazioni")
            if self.fixes_unmatched:
                lines.append(f"Regole senza match:   {len(self.fixes_unmatched)}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Parsing e scrittura SRT
# ---------------------------------------------------------------------------

TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})"
)


def _to_seconds(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def _to_timestamp(seconds: float) -> str:
    total_ms = round(seconds * 1000)
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def parse_srt(path: str) -> list[Cue]:
    """Legge un file SRT e restituisce la lista dei segmenti."""
    content = Path(path).read_text(encoding="utf-8-sig")
    blocks = re.split(r"\n\s*\n", content.strip())
    cues = []
    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) < 2:
            continue
        time_line_idx = next((i for i, l in enumerate(lines) if TIME_RE.search(l)), None)
        if time_line_idx is None:
            continue
        m = TIME_RE.search(lines[time_line_idx])
        start = _to_seconds(*m.groups()[:4])
        end = _to_seconds(*m.groups()[4:])
        text = " ".join(lines[time_line_idx + 1:]).strip()
        cues.append(Cue(index=len(cues) + 1, start=start, end=end, text=text))
    return cues


def write_srt(cues: list[Cue], path: str) -> None:
    """Scrive la lista di segmenti in un file SRT."""
    blocks = []
    for i, c in enumerate(cues, start=1):
        blocks.append(
            f"{i}\n{_to_timestamp(c.start)} --> {_to_timestamp(c.end)}\n{c.text}\n"
        )
    Path(path).write_text("\n".join(blocks), encoding="utf-8")


# ---------------------------------------------------------------------------
# Glossario
# ---------------------------------------------------------------------------

DEFAULT_GLOSSARY = {
    "Garacian": "Gracián",
    "Fierdrix Nietzsche": "Friedrich Nietzsche",
    "La Roche-Foucault": "La Rochefoucauld",
    "La Roche Foucault": "La Rochefoucauld",
    "culturana": "culterana",
}


def load_glossary(path: str) -> dict:
    """Carica un glossario da file JSON: {\"errore\": \"correzione\"}."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def apply_glossary(cues: list[Cue], glossary: dict, report: Report) -> None:
    """Applica le correzioni del glossario a ogni segmento, registrando le modifiche."""
    items = sorted(glossary.items(), key=lambda kv: len(kv[0]), reverse=True)
    for cue in cues:
        original = cue.text
        new_text = original
        for wrong, right in items:
            pattern = re.compile(re.escape(wrong), re.IGNORECASE)
            new_text = pattern.sub(right, new_text)
        if new_text != original:
            report.corrections.append((cue.index, original, new_text))
            cue.text = new_text


# ---------------------------------------------------------------------------
# Correzioni manuali (--fixes)
# ---------------------------------------------------------------------------

_FIX_SEP = re.compile(r"\s->\s")


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return s[1:-1]
    return s


def load_fixes(path: str) -> list[tuple[str, str]]:
    """
    Legge il file di correzioni. Ogni riga valida ha la forma:
        vecchio testo -> nuovo testo
    Righe vuote e righe che iniziano con '#' sono ignorate.
    """
    fixes = []
    for num, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = _FIX_SEP.split(line, maxsplit=1)
        if len(parts) != 2:
            raise ValueError(f"{path}, riga {num}: formato non valido, atteso 'vecchio -> nuovo'")
        old, new = _unquote(parts[0]), _unquote(parts[1])
        if not old:
            raise ValueError(f"{path}, riga {num}: il testo da sostituire è vuoto")
        fixes.append((old, new))
    return fixes


def apply_fixes(cues: list[Cue], fixes: list[tuple[str, str]], report: Report) -> None:
    """Applica le correzioni manuali come sostituzioni letterali sul testo dei segmenti."""
    for old, new in fixes:
        hits = 0
        for cue in cues:
            if old in cue.text:
                hits += cue.text.count(old)
                cue.text = cue.text.replace(old, new)
        if hits:
            report.fix_hits[old] = report.fix_hits.get(old, 0) + hits
        else:
            report.fixes_unmatched.append(old)


# ---------------------------------------------------------------------------
# Unione dei segmenti brevi
# ---------------------------------------------------------------------------

SENTENCE_END = re.compile(r"[.!?…»\"”:;]\s*$")


def merge_cues(cues: list[Cue], max_duration: float = 6.0, max_chars: int = 120,
               max_gap: float = 0.8, report: Report | None = None) -> list[Cue]:
    """
    Unisce segmenti consecutivi fino a una durata o lunghezza massima.
    Si ferma a fine frase se il blocco ha già una durata ragionevole.
    Non unisce se c'è una pausa più lunga di max_gap secondi.
    """
    if not cues:
        return []

    merged = []
    current = Cue(cues[0].index, cues[0].start, cues[0].end, cues[0].text)
    groups = 0

    for nxt in cues[1:]:
        gap = nxt.start - current.end
        duration = nxt.end - current.start
        new_len = len(current.text) + 1 + len(nxt.text)
        ends_sentence = bool(SENTENCE_END.search(current.text))

        can_merge = (
            gap <= max_gap
            and duration <= max_duration
            and new_len <= max_chars
            and not (ends_sentence and (current.end - current.start) >= 2.5)
        )

        if can_merge:
            current.end = nxt.end
            current.text = f"{current.text} {nxt.text}"
            groups += 1
        else:
            merged.append(current)
            current = Cue(nxt.index, nxt.start, nxt.end, nxt.text)

    merged.append(current)

    for i, c in enumerate(merged, start=1):
        c.index = i

    if report is not None:
        report.merged_groups = groups
    return merged


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def review_cues(cues: list[Cue], glossary: dict | None = None,
                fixes: list[tuple[str, str]] | None = None,
                merge: bool = True, report: Report | None = None) -> list[Cue]:
    """
    Applica glossario, unione e correzioni manuali, nell'ordine corretto.
    Le correzioni manuali vanno dopo l'unione, perché il file di revisione
    contiene il testo già unito.
    """
    report = report or Report()
    report.cues_in = len(cues)

    if glossary:
        apply_glossary(cues, glossary, report)

    if merge:
        cues = merge_cues(cues, report=report)

    if fixes:
        apply_fixes(cues, fixes, report)

    report.cues_out = len(cues)
    return cues


def review_srt(input_path: str, output_path: str, glossary: dict | None = None,
               fixes_path: str | None = None, merge: bool = True,
               report_path: str | None = None) -> Report:
    """Legge, rivede e salva un file SRT. Restituisce il report delle modifiche."""
    cues = parse_srt(input_path)
    fixes = load_fixes(fixes_path) if fixes_path else None
    report = Report()
    cues = review_cues(cues, glossary=glossary, fixes=fixes, merge=merge, report=report)
    write_srt(cues, output_path)

    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report.summary() + "\n\n")
            if report.corrections:
                f.write("Correzioni glossario:\n")
                for idx, before, after in report.corrections:
                    f.write(f"[{idx}] {before}\n    -> {after}\n")
                f.write("\n")
            if report.fix_hits:
                f.write("Correzioni manuali applicate:\n")
                for old, n in report.fix_hits.items():
                    f.write(f"  x{n}  {old}\n")
                f.write("\n")
            if report.fixes_unmatched:
                f.write("Correzioni senza corrispondenza (controllare il testo):\n")
                for old in report.fixes_unmatched:
                    f.write(f"  {old}\n")

    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Revisione di file SRT tradotti.")
    parser.add_argument("input", help="File SRT di ingresso")
    parser.add_argument("-o", "--output", default=None,
                        help="File SRT di uscita (default: <input>_rev.srt)")
    parser.add_argument("--glossary", default=None,
                        help="File JSON con correzioni {errore: correzione} (default: glossario interno)")
    parser.add_argument("--fixes", default=None,
                        help="File di testo con correzioni manuali 'vecchio -> nuovo'")
    parser.add_argument("--no-merge", action="store_true", help="Non unire i segmenti brevi")
    parser.add_argument("--report", default=None, help="File di testo con il report delle modifiche")
    args = parser.parse_args()

    if not Path(args.input).exists():
        print(f"[errore] File non trovato: {args.input}", file=sys.stderr)
        sys.exit(1)
    if args.fixes and not Path(args.fixes).exists():
        print(f"[errore] File di correzioni non trovato: {args.fixes}", file=sys.stderr)
        sys.exit(1)

    glossary = load_glossary(args.glossary) if args.glossary else DEFAULT_GLOSSARY
    output = args.output or str(Path(args.input).with_name(Path(args.input).stem + "_rev.srt"))

    try:
        report = review_srt(args.input, output, glossary=glossary, fixes_path=args.fixes,
                            merge=not args.no_merge, report_path=args.report)
    except ValueError as e:
        print(f"[errore] {e}", file=sys.stderr)
        sys.exit(1)

    print(report.summary())
    if report.fixes_unmatched:
        print("[attenzione] Correzioni senza corrispondenza:")
        for old in report.fixes_unmatched:
            print(f"    {old}")
    print(f"[ok] File salvato in: {output}")


if __name__ == "__main__":
    main()
