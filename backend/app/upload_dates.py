"""Matching a list of channel upload dates (date, title, file name) to the library's videos.

Two layouts of the channel's list are read. Text (.txt): per upload a few lines with its title
(also as "[title](https://t.me/...)", for a republished video "Originally Published: January 24,
2020"), ending in "MM/DD/YYYY <file name>". Word (.docx): per upload a date line (MM/DD/YYYY;
for republished videos "Originally Published: January 21, 2020"),
"Text: <title>", "File name: <file>" and a "-----" line. Titles in the library differ a little
(":" saved as "_" or "：", Telegram links added, abbreviations), so both sides are normalised; a
near match must have the same numbers ("part 2" never matches "part 3"), and a title that several
videos share is left for an admin, never guessed.
"""

import difflib
import html
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime

NEAR = 0.85                    # similarity a different spelling needs
# Words that make another video of the same name: never ignored in a near match.
VARIANT_WORDS = {"spanish", "russian", "english", "french", "german", "italian", "portuguese", "dutch",
                 "version", "clip", "trailer", "sneak", "preview", "teaser", "update", "mirrored",
                 "extended", "short", "shorter", "full", "translated", "translation", "subtitles"}
ABBREVIATIONS = [(r"\bahk\b", "alien human kind"), (r"\bapp\b", "appendix")]


@dataclass
class Entry:
    uploaded_on: date
    title: str = ""
    file: str = ""
    other_names: list[str] = field(default_factory=list)   # more title lines of the entry
    original: bool = False   # the date is a stated first publication ("Published Jun 19, 2020")

    def names(self) -> list[str]:
        return [self.title, *self.other_names, self.file]


@dataclass
class Match:
    entry: Entry
    video_ids: list[str] = field(default_factory=list)
    how: str = "none"          # exact | near 0.91 | ambiguous | none
    best: str = ""             # closest title, for the report when nothing matched


def parse(data: bytes) -> list[Entry]:
    """Either layout: a .docx (a zip file) or text."""
    return parse_docx(data) if data[:2] == b"PK" else parse_text(data.decode("utf-8-sig", errors="replace"))


ANCHOR = re.compile(r"^(\d{1,2}/\d{1,2}/\d{4})\s+(.+)$")
NOISE = re.compile(r"^(downloaded with|via\W|subscribe\b|@\w+$)", re.I)   # captions bots add
LINK = re.compile(r"^\[(.+)\]\((https?://[^)]*)\)$")


def parse_text(text_: str) -> list[Entry]:
    """The text layout: every line "MM/DD/YYYY <file name>" ends an upload; the lines before it
    (since the previous one) hold its title, and maybe its original publication date."""
    entries: list[Entry] = []
    block: list[str] = []
    for line in (raw.strip().strip("*").strip() for raw in text_.splitlines()):   # "**bold**"
        if not line:
            continue
        anchor = ANCHOR.match(line)
        when = anchor and parse_date(anchor.group(1))
        if not when:
            block.append(line)
            continue
        original = False
        linked: list[str] = []
        plain: list[str] = []
        for b in block:
            if b.lower().startswith(("originally published", "published ")):
                if orig := parse_date(b):
                    when, original = min(when, orig), True   # republished: when it first came out
            elif link := LINK.match(b):
                linked.append(link.group(1))
            elif not parse_date(b) and not NOISE.match(b):
                plain.append(b)
        # The linked title, then the block's first line (the title; a description may follow),
        # then the lines nearest the date line.
        short = [b for b in plain if len(b) <= 160]
        names = list(dict.fromkeys([*reversed(linked), *short[:1], *reversed(short[1:])][:5]))
        entries.append(Entry(when, names[0] if names else "", anchor.group(2).strip(), names[1:], original))
        block = []
    return entries


def parse_docx(data: bytes) -> list[Entry]:
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode()
    lines = [html.unescape(re.sub(r"<[^>]+>", "", p)).strip()
             for p in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S)]
    return parse_lines([line for line in lines if line])


DATE_FORMATS = ["%m/%d/%Y", "%B %d, %Y", "%B %d,%Y", "%b %d, %Y", "%b %d,%Y", "%d %B %Y", "%d %b %Y"]


def parse_date(line: str) -> date | None:
    """"01/28/2022", "Nov 13, 2019", "26 december 2023", and for republished videos
    "Originally Published: January 21, 2020" or "Published on Mar 19, 2020"."""
    line = re.sub(r"^((originally )?published( on)?:?)\s*", "", line.strip(), flags=re.I)
    if len(line) > 20:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(line, fmt).date()  # month names in any case
        except ValueError:
            continue
    return None


def parse_lines(lines: list[str]) -> list[Entry]:
    entries: list[Entry] = []
    cur: Entry | None = None
    for line in lines:
        if when := parse_date(line):
            cur = Entry(when)
            entries.append(cur)
        elif cur and line.startswith("Text:"):
            cur.title = line[5:].strip()
        elif cur and line.startswith("File name:"):
            cur.file = line[10:].strip()
    return entries


def norm(s: str | None) -> str:
    s = re.sub(r"\(?https?://\S+\)?", " ", s or "")
    s = re.sub(r"\(\d{3,4} x \d{3,4}\)", " ", s)             # "(854 x 480)" from downloads
    # A YouTube id yt-dlp put in the file name: "Title [gokOOUtBDfgt].mp4", "Title_QMvPntHbmRI.mp4"
    s = re.sub(r"\s*\[[A-Za-z0-9_-]{10,12}\](?=\.\w{2,4}$|$)", "", s.strip())
    s = re.sub(r"[_ -](?=[A-Za-z0-9_-]{11}\.\w{2,4}$)(?=[^.]*[a-z])(?=[^.]*[A-Z0-9])[A-Za-z0-9_-]{11}(?=\.\w{2,4}$)",
               "", s)
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"[^\w\s.]", " ", s)                         # "⧸", "：" and other punctuation: a space
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\.(mp4|mov|mkv|webm|avi)$", "", s.strip())
    s = " ".join(re.sub(r"[^a-z0-9]+", " ", s.replace("_", " ")).split())
    for pattern, full in ABBREVIATIONS:
        s = re.sub(pattern, full, s)
    return s


def match(entries: list[Entry], videos: list[tuple[str, str]]) -> list[Match]:
    """videos: (id, title). Each entry gets the video(s) with its title or file name."""
    keyed = [(vid, norm(title)) for vid, title in videos]
    by_key: dict[str, list[str]] = {}
    for vid, key in keyed:
        if key:
            by_key.setdefault(key, []).append(vid)
    out = []
    for e in entries:
        keys = [k for k in dict.fromkeys(norm(n) for n in e.names()) if k]
        m = Match(e)
        exact = next((by_key[k] for k in keys if k in by_key), None)
        if exact:
            m.video_ids, m.how = list(exact), "exact" if len(exact) == 1 else "ambiguous"
        else:
            best, score = None, 0.0
            for k in keys:
                digits = re.findall(r"\d+", k)
                for vid, key in keyed:
                    if re.findall(r"\d+", key) != digits or (set(k.split()) ^ set(key.split())) & VARIANT_WORDS:
                        continue
                    r = difflib.SequenceMatcher(None, k, key).ratio()
                    if r > score:
                        best, score = (vid, key), r
            if best and score >= NEAR:
                m.video_ids, m.how = [best[0]], f"near {score:.2f}"
            elif best:
                m.best = best[1]
        out.append(m)
    # One video named by several entries (a re-upload): the earliest date, the others reported.
    seen: dict[str, Match] = {}
    for m in sorted(out, key=lambda m: m.entry.uploaded_on):
        if len(m.video_ids) == 1:
            vid = m.video_ids[0]
            if vid in seen:
                m.how, m.video_ids = f"later upload of a matched video ({seen[vid].entry.uploaded_on})", []
            else:
                seen[vid] = m
    return out
