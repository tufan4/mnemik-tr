"""Incremental, stdlib-only Google Takeout parser (JSON, HTML, ZIP) for Mnemik.

Supports Turkish and English MyActivity exports for:
- Gemini Apps / Gemini Uygulamalari -> source_client='gemini_web'
- AI Mode / AI Modu                 -> source_client='google_ai_mode'
- Search / Arama                    -> source_client='google_search' (high-signal clusters only)

Segments conversations strictly by time gaps (default: 6+ hours) so mobile threads
reused days later for unrelated topics are never conflated.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .store import BrainStore
from .textnorm import fold_tr

TARGET_FILENAMES = {
    "etkinliğim.json",
    "etkinligim.json",
    "myactivity.json",
    "etkinliğim.html",
    "etkinligim.html",
    "myactivity.html",
}

TR_MONTHS = {
    "oca": 1,
    "ocak": 1,
    "sub": 2,
    "subat": 2,
    "mar": 3,
    "mart": 3,
    "nis": 4,
    "nisan": 4,
    "may": 5,
    "mayis": 5,
    "haz": 6,
    "haziran": 6,
    "tem": 7,
    "temmuz": 7,
    "agu": 8,
    "agustos": 8,
    "eyl": 9,
    "eylul": 9,
    "eki": 10,
    "ekim": 10,
    "kas": 11,
    "kasim": 11,
    "ara": 12,
    "aralik": 12,
}

EN_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

# Noise titles to skip in Gemini / AI Mode
_SKIP_GEMINI_EXACT = {
    "onceki geri bildirim temizlendi.",
    "geri bildirim gonderildi.",
    "feedback sent.",
    "previous feedback cleared.",
    "google lens ile arama yapildi",
    "searched with google lens",
    "gemini uygulamalari kullanildi",
    "used gemini apps",
}

# Low-signal search queries (navigational, one-off utility, generic sites)
_NOISE_SEARCH_EXACT = {
    "google",
    "youtube",
    "instagram",
    "twitter",
    "x",
    "facebook",
    "whatsapp",
    "whatsapp web",
    "gmail",
    "translate",
    "ceviri",
    "google ceviri",
    "google translate",
    "hava durumu",
    "saat kac",
    "dolar",
    "euro",
    "altin",
    "sahibinden",
    "hepsiburada",
    "trendyol",
    "n11",
    "amazon",
    "netflix",
    "spotify",
    "twitch",
    "kick",
    "reddit",
    "linkedin",
    "github",
    "chatgpt",
    "gemini",
    "claude",
    "e devlet",
    "edevlet",
    "turkiye.gov.tr",
    "mhrs",
    "enabiz",
    "e nabiz",
    "obs",
    "meb",
    "osym",
    "yks",
    "haberler",
    "son dakika",
    "mac sonucu",
    "canli skor",
    "mackolik",
    "iddaa",
    "nesine",
    "bilyoner",
    "misli",
    "tutur",
    "kavbet",
    "bet",
    "casino",
    "slot",
    "speedtest",
    "hiz testi",
    "ip adresim",
    "what is my ip",
    "my ip",
    "maps",
    "haritalar",
    "google maps",
    "yandex",
    "bing",
    "wikipedia",
    "eksisozluk",
    "eksi sozluk",
    "donanimhaber",
    "technopat",
    "r10",
    "pinterest",
    "tiktok",
    "telegram",
    "discord",
    "steam",
    "epic games",
    "valorant",
    "lol",
    "cs2",
}

_SEARCH_STOPWORDS = {
    "nedir",
    "nasil",
    "neden",
    "icin",
    "ile",
    "ve",
    "veya",
    "bir",
    "bu",
    "su",
    "o",
    "ne",
    "kac",
    "en",
    "iyi",
    "yeni",
    "son",
    "guncel",
    "ucretsiz",
    "bedava",
    "indir",
    "izle",
    "oku",
    "fiyat",
    "fiyati",
    "fiyatlari",
    "online",
    "turkce",
    "ingilizce",
    "ceviri",
    "anlami",
    "demek",
    "kadar",
    "gore",
    "olan",
    "olarak",
    "daha",
    "cok",
    "the",
    "and",
    "for",
    "with",
    "how",
    "what",
    "why",
    "best",
    "free",
    "download",
    "to",
    "in",
    "of",
    "on",
    "is",
    "are",
    "from",
    "vs",
    "2024",
    "2025",
    "2026",
}

# Sensitive data redaction patterns
_REDACT_PATTERNS = [
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{16,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(AIza[0-9A-Za-z_-]{20,})\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9_]{20,})\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\b(eyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,})\b"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)\b(bearer\s+[A-Za-z0-9._-]{20,})\b"), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(
            r"(?i)(api[_-]?key|token|secret|password|sifre|parola)\s*[:=]\s*['\"]?([^\s'\"]{8,})['\"]?"
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+?90\s?)?0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)"), "[REDACTED_PHONE]"),
]

# Boilerplate AI filler openers/closers to trim during local compression
_AI_BOILERPLATE_RE = re.compile(
    r"^(?:"
    r"harika bir soru[!.]*\s*|"
    r"cok guzel bir soru[!.]*\s*|"
    r"elbette[,!.]*\s*|"
    r"tabii ki[,!.]*\s*|"
    r"kesinlikle[,!.]*\s*|"
    r"memnuniyetle[,!.]*\s*|"
    r"sure[,!.]*\s*|"
    r"of course[,!.]*\s*|"
    r"certainly[,!.]*\s*|"
    r"great question[!.]*\s*|"
    r"merhaba[,!.]*\s*|"
    r"selam[,!.]*\s*"
    r")+",
    re.IGNORECASE,
)

_AI_CLOSER_RE = re.compile(
    r"(?:baska bir konuda yardimci olabilir miyim|umarim bu bilgiler yardimci|isterseniz.*detaylandirabilirim|"
    r"let me know if you|hope this helps|would you like me to).*$",
    re.IGNORECASE | re.DOTALL,
)

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_MULTI_WS_RE = re.compile(r"[ \t]{2,}")

# Date patterns inside HTML content cells
_TR_DATE_RE = re.compile(
    r"(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(\d{4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(GMT[+-]\d{2}:?\d{2}|UTC|TRT)?",
    re.IGNORECASE,
)
_EN_DATE_RE = re.compile(
    r"([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?\s*(GMT[+-]\d{2}:?\d{2}|UTC|EDT|EST|PDT|PST)?",
    re.IGNORECASE,
)


@dataclass
class TakeoutEvent:
    source_client: str  # gemini_web | google_ai_mode | google_search
    account: str  # e.g. Takeout2
    timestamp: datetime  # UTC
    prompt: str  # User query / prompt
    response: str = ""  # AI response (plain text)
    conversation_url: str = ""  # Optional Gemini app URL
    source_path: str = ""


@dataclass
class TakeoutSegment:
    segment_id: str
    source_client: str
    account: str
    start_ts: datetime
    end_ts: datetime
    events: list[TakeoutEvent] = field(default_factory=list)
    title: str = ""
    conversation_id: str = ""
    source_path: str = ""


class _PlainTextHTMLParser(HTMLParser):
    """Convert HTML snippets into clean plain text while preserving paragraph/code boundaries."""

    _BLOCK_TAGS = frozenset(
        {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._in_pre = False
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "img", "svg"}:
            if t in {"script", "style", "svg"}:
                self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == "pre":
            self._in_pre = True
            self._parts.append("\n```\n")
        elif t == "li":
            self._parts.append("\n- ")
        elif t in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if t == "pre" and self._in_pre:
            self._in_pre = False
            self._parts.append("\n```\n")
        elif t in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not data:
            return
        self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        raw = raw.replace("\xa0", " ")
        lines = [line.rstrip() for line in raw.splitlines()]
        joined = "\n".join(lines)
        return _MULTI_NL_RE.sub("\n\n", joined).strip()


def html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    p = _PlainTextHTMLParser()
    p.feed(raw_html)
    p.close()
    return p.get_text()


class _TakeoutHTMLCellParser(HTMLParser):
    """Streaming parser for Google Takeout MyActivity.html outer-cell cards."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cards: list[dict[str, Any]] = []
        self._in_card = False
        self._card_depth = 0
        self._in_header = False
        self._header_depth = 0
        self._in_body_cell = False
        self._body_depth = 0
        self._in_p = False
        self._in_pre = False
        self._skip_depth = 0

        self._cur_header: list[str] = []
        self._cur_body_lines: list[str] = []
        self._cur_response_parts: list[str] = []
        self._cur_links: list[str] = []
        self._seen_body_cell = False
        self._past_first_p = False

    def _start_card(self) -> None:
        self._in_card = True
        self._card_depth = 1
        self._cur_header = []
        self._cur_body_lines = []
        self._cur_response_parts = []
        self._cur_links = []
        self._seen_body_cell = False
        self._past_first_p = False

    def _finish_card(self) -> None:
        self._in_card = False
        header = "".join(self._cur_header).replace("\xa0", " ").strip()
        body_text = "".join(self._cur_body_lines).replace("\xa0", " ").strip()
        resp_text = "".join(self._cur_response_parts).replace("\xa0", " ").strip()
        if header or body_text:
            self.cards.append(
                {
                    "header": header,
                    "body": body_text,
                    "response": resp_text,
                    "links": list(self._cur_links),
                }
            )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""

        if t in {"script", "style", "svg"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if t == "div":
            if not self._in_card and "outer-cell" in cls:
                self._start_card()
                return
            if self._in_card:
                self._card_depth += 1
                if not self._in_header and "header-cell" in cls:
                    self._in_header = True
                    self._header_depth = 1
                    return
                if self._in_header:
                    self._header_depth += 1
                    return
                if (
                    not self._seen_body_cell
                    and "content-cell" in cls
                    and "mdl-typography--body-1" in cls
                    and "mdl-typography--text-right" not in cls
                    and "mdl-typography--caption" not in cls
                ):
                    self._in_body_cell = True
                    self._seen_body_cell = True
                    self._body_depth = 1
                    return
                if self._in_body_cell:
                    self._body_depth += 1
                    return

        if not self._in_body_cell:
            return

        if t == "a":
            href = attr_map.get("href") or ""
            if href and not href.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4")):
                self._cur_links.append(href)
        elif t == "br":
            if self._past_first_p:
                self._cur_response_parts.append("\n")
            else:
                self._cur_body_lines.append("\n")
        elif t in {"p", "li", "h1", "h2", "h3", "h4", "blockquote"}:
            self._past_first_p = True
            self._in_p = True
            self._cur_response_parts.append("\n- " if t == "li" else "\n")
        elif t == "pre":
            self._past_first_p = True
            self._in_pre = True
            self._cur_response_parts.append("\n```\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return

        if t == "div" and self._in_card:
            if self._in_header:
                self._header_depth -= 1
                if self._header_depth <= 0:
                    self._in_header = False
            if self._in_body_cell:
                self._body_depth -= 1
                if self._body_depth <= 0:
                    self._in_body_cell = False
            self._card_depth -= 1
            if self._card_depth <= 0:
                self._finish_card()
            return

        if not self._in_body_cell:
            return

        if t == "pre" and self._in_pre:
            self._in_pre = False
            self._cur_response_parts.append("\n```\n")
        elif t in {"p", "li", "h1", "h2", "h3", "h4", "blockquote"}:
            self._in_p = False
            self._cur_response_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth or not data or not self._in_card:
            return
        if self._in_header:
            self._cur_header.append(data)
        elif self._in_body_cell:
            if self._past_first_p:
                self._cur_response_parts.append(data)
            else:
                self._cur_body_lines.append(data)


def _parse_tz_offset(tz_str: str | None) -> timezone:
    if not tz_str:
        return UTC
    s = tz_str.strip().upper()
    if s in {"UTC", "GMT", "Z"}:
        return UTC
    if s == "TRT":
        return timezone(timedelta(hours=3))
    m = re.match(r"GMT([+-])(\d{2}):?(\d{2})", s)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(timedelta(hours=sign * int(m.group(2)), minutes=sign * int(m.group(3))))
    return UTC


def parse_timestamp(raw: str) -> datetime | None:
    """Parse ISO-8601, Turkish Takeout HTML, or English Takeout HTML timestamps into UTC."""
    if not raw:
        return None
    s = raw.strip()
    # 1. ISO 8601 (JSON)
    try:
        iso = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except ValueError:
        pass

    # 2. Turkish / Day-Month-Year format: "6 Ara 2026 12:42:26 GMT+03:00"
    m = _TR_DATE_RE.search(s)
    if m:
        day = int(m.group(1))
        mon_key = fold_tr(m.group(2)).strip(".")
        month = TR_MONTHS.get(mon_key) or EN_MONTHS.get(mon_key)
        if month:
            year = int(m.group(3))
            hour = int(m.group(4))
            minute = int(m.group(5))
            second = int(m.group(6) or 0)
            tz = _parse_tz_offset(m.group(7))
            try:
                return datetime(year, month, day, hour, minute, second, tzinfo=tz).astimezone(UTC)
            except ValueError:
                pass

    # 3. English Month-Day-Year format: "Dec 6, 2026, 12:42:26 PM GMT+03:00"
    m = _EN_DATE_RE.search(s)
    if m:
        mon_key = m.group(1).lower().strip(".")
        month = EN_MONTHS.get(mon_key)
        if month:
            day = int(m.group(2))
            year = int(m.group(3))
            hour = int(m.group(4))
            minute = int(m.group(5))
            second = int(m.group(6) or 0)
            ampm = (m.group(7) or "").upper()
            if ampm == "PM" and hour < 12:
                hour += 12
            elif ampm == "AM" and hour == 12:
                hour = 0
            tz = _parse_tz_offset(m.group(8))
            try:
                return datetime(year, month, day, hour, minute, second, tzinfo=tz).astimezone(UTC)
            except ValueError:
                pass

    return None


def _match_source_text(text: str) -> str | None:
    folded = fold_tr(text)
    if not folded:
        return None
    if "gemini" in folded:
        return "gemini_web"
    if "ai modu" in folded or "ai mode" in folded:
        return "google_ai_mode"
    if "arama" in folded or "search" in folded:
        return "google_search"
    return None


def detect_source_client(path_hint: str, header: str = "") -> str | None:
    """Map header or immediate parent folder (TR or EN) to canonical Mnemik source_client."""
    # 1. Header inside the record is authoritative (avoids false matches from outer folder names like '... GEMINI VERILERI').
    hit = _match_source_text(header)
    if hit:
        return hit
    # 2. Fall back to immediate parent folder name only.
    parts = [p for p in re.split(r"[\\/!]+", path_hint) if p]
    parent_folder = parts[-2] if len(parts) >= 2 else (parts[-1] if parts else "")
    return _match_source_text(parent_folder)


def detect_account_label(path_hint: str) -> str:
    """Extract account folder name (e.g., Takeout1, Takeout2, Takeout5) from path."""
    parts = re.split(r"[\\/]+", path_hint)
    for part in parts:
        if re.match(r"(?i)^takeout[\w-]*$", part):
            return part
    return "Takeout"


def redact_sensitive(text: str) -> str:
    """Strip likely API keys, tokens, emails, and phone numbers locally."""
    out = text
    for pat, repl in _REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def _clean_prompt_title(source_client: str, raw_title: str) -> str:
    t = raw_title.replace("\xa0", " ").strip()
    if source_client == "gemini_web":
        t = re.sub(r"\s+sorgusuna yanıt istendi$", "", t, flags=re.IGNORECASE)
        t = re.sub(r"\s+sorgusuna yanit istendi$", "", t, flags=re.IGNORECASE)
        t = re.sub(r"^Prompted\s+", "", t, flags=re.IGNORECASE)
    elif source_client == "google_search":
        t = re.sub(r"\s+araması yaptınız$", "", t, flags=re.IGNORECASE)
        t = re.sub(r"\s+aramasi yaptiniz$", "", t, flags=re.IGNORECASE)
        t = re.sub(r"^Searched for\s+", "", t, flags=re.IGNORECASE)
    return t.strip()


def _is_search_visit_noise(raw_title: str) -> bool:
    folded = fold_tr(raw_title)
    if "sayfasini ziyaret ettiniz" in folded or "ziyaret ettiniz" in folded:
        return True
    if folded.startswith("visited ") or "viewed " in folded:
        return True
    return bool("google lens" in folded or "reklam" in folded)


def _extract_ai_mode_qa(title: str, resp_text: str) -> tuple[str, str]:
    """Split AI Mode's combined 'İsteminiz / Arama'nın yanıtı' block cleanly."""
    prompt = title.strip()
    response = resp_text.strip()
    m = re.search(
        r"(?:İsteminiz|Isteminiz|Your prompt)\s*:?\s*\n?(.*?)\n+(?:Arama['’]?nın yanıtı|Aramanin yaniti|Search['’]?s response)\s*:?\s*\n?(.*)",
        response,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m:
        extracted_p = m.group(1).strip()
        extracted_r = m.group(2).strip()
        if extracted_p and (not prompt or len(extracted_p) > len(prompt) or "lens" in fold_tr(prompt)):
            prompt = extracted_p
        response = extracted_r
    return prompt, response


def parse_json_content(raw_text: str, *, path_hint: str, account: str) -> list[TakeoutEvent]:
    """Parse a Google Takeout MyActivity.json / Etkinliğim.json payload."""
    try:
        data = json.loads(raw_text)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []

    events: list[TakeoutEvent] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        header = str(item.get("header") or "")
        src = detect_source_client(path_hint, header)
        if not src:
            continue

        ts = parse_timestamp(str(item.get("time") or ""))
        if ts is None:
            continue

        raw_title = str(item.get("title") or "").strip()
        if not raw_title:
            continue

        if src == "google_search":
            if _is_search_visit_noise(raw_title):
                continue
            prompt = _clean_prompt_title(src, raw_title)
            if not prompt:
                continue
            events.append(
                TakeoutEvent(
                    source_client=src,
                    account=account,
                    timestamp=ts,
                    prompt=redact_sensitive(prompt),
                    source_path=path_hint,
                )
            )
            continue

        # Gemini or AI Mode
        if fold_tr(raw_title) in _SKIP_GEMINI_EXACT and not item.get("safeHtmlItem"):
            continue

        html_chunks: list[str] = []
        for sitem in item.get("safeHtmlItem") or []:
            if isinstance(sitem, dict) and sitem.get("html"):
                html_chunks.append(html_to_text(str(sitem["html"])))
        resp_text = "\n\n".join(c for c in html_chunks if c).strip()

        prompt = _clean_prompt_title(src, raw_title)
        if src == "google_ai_mode":
            prompt, resp_text = _extract_ai_mode_qa(prompt, resp_text)

        if fold_tr(prompt) in _SKIP_GEMINI_EXACT and not resp_text:
            continue
        if not prompt and not resp_text:
            continue

        conv_url = ""
        for det in item.get("details") or []:
            if isinstance(det, dict):
                u = str(det.get("url") or det.get("name") or "")
                if "gemini.google.com/app/" in u:
                    conv_url = u
                    break

        events.append(
            TakeoutEvent(
                source_client=src,
                account=account,
                timestamp=ts,
                prompt=redact_sensitive(prompt),
                response=redact_sensitive(resp_text),
                conversation_url=conv_url,
                source_path=path_hint,
            )
        )
    return events


def parse_html_content(raw_html: str, *, path_hint: str, account: str) -> list[TakeoutEvent]:
    """Parse a Google Takeout MyActivity.html / Etkinliğim.html payload using stdlib HTMLParser."""
    parser = _TakeoutHTMLCellParser()
    parser.feed(raw_html)
    parser.close()

    events: list[TakeoutEvent] = []
    for card in parser.cards:
        header = card["header"]
        src = detect_source_client(path_hint, header)
        if not src:
            continue

        body_lines = [ln.strip() for ln in card["body"].splitlines() if ln.strip()]
        if not body_lines:
            continue

        # Find timestamp line (usually the last line of body_lines before <p> response)
        ts: datetime | None = None
        ts_idx = -1
        for i in range(len(body_lines) - 1, -1, -1):
            parsed = parse_timestamp(body_lines[i])
            if parsed is not None:
                ts = parsed
                ts_idx = i
                break
        if ts is None:
            continue

        # First line is the main action/prompt; ignore attachment lines like "1 dosya eklendi." or "- file.png"
        prompt_lines = []
        for idx, ln in enumerate(body_lines):
            if idx == ts_idx:
                continue
            folded = fold_tr(ln)
            if re.match(r"^\d+\s+(dosya eklendi|file attached|files attached)", folded):
                continue
            if re.match(r"^-\s+.*\.(png|jpg|jpeg|webp|gif|mp4|pdf)$", folded):
                continue
            prompt_lines.append(ln)

        raw_title = " ".join(prompt_lines).strip()
        if not raw_title:
            continue

        if src == "google_search":
            if _is_search_visit_noise(raw_title):
                continue
            prompt = _clean_prompt_title(src, raw_title)
            if not prompt:
                continue
            events.append(
                TakeoutEvent(
                    source_client=src,
                    account=account,
                    timestamp=ts,
                    prompt=redact_sensitive(prompt),
                    source_path=path_hint,
                )
            )
            continue

        resp_text = _MULTI_NL_RE.sub("\n\n", card["response"]).strip()
        prompt = _clean_prompt_title(src, raw_title)
        if src == "google_ai_mode":
            prompt, resp_text = _extract_ai_mode_qa(prompt, resp_text)

        if fold_tr(prompt) in _SKIP_GEMINI_EXACT and not resp_text:
            continue

        conv_url = ""
        for u in card["links"]:
            if "gemini.google.com/app/" in u:
                conv_url = u
                break

        events.append(
            TakeoutEvent(
                source_client=src,
                account=account,
                timestamp=ts,
                prompt=redact_sensitive(prompt),
                response=redact_sensitive(resp_text),
                conversation_url=conv_url,
                source_path=path_hint,
            )
        )
    return events


def discover_and_parse_takeout(target: Path) -> tuple[list[TakeoutEvent], list[str]]:
    """Recursively discover and parse Takeout JSON, HTML, and ZIP files, ignoring media."""
    events: list[TakeoutEvent] = []
    scanned_files: list[str] = []

    def _handle_text(name: str, text: str, path_hint: str) -> None:
        acc = detect_account_label(path_hint)
        lower = name.lower()
        if lower.endswith(".json"):
            events.extend(parse_json_content(text, path_hint=path_hint, account=acc))
            scanned_files.append(path_hint)
        elif lower.endswith(".html"):
            events.extend(parse_html_content(text, path_hint=path_hint, account=acc))
            scanned_files.append(path_hint)

    def _handle_zip(zpath: Path) -> None:
        try:
            with zipfile.ZipFile(zpath, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    base = Path(info.filename).name.lower()
                    if base in TARGET_FILENAMES and info.file_size <= 256 * 1024**2:
                        raw = zf.read(info).decode("utf-8", errors="replace")
                        _handle_text(base, raw, f"{zpath}!/{info.filename}")
        except (OSError, zipfile.BadZipFile):
            return

    if target.is_file():
        if target.suffix.lower() == ".zip":
            _handle_zip(target)
        elif target.name.lower() in TARGET_FILENAMES or target.suffix.lower() in {".json", ".html"}:
            _handle_text(target.name, target.read_text(encoding="utf-8", errors="replace"), str(target))
    elif target.is_dir():
        for f in sorted(target.rglob("*")):
            if f.is_symlink() or not f.is_file():
                continue
            low_name = f.name.lower()
            if f.suffix.lower() == ".zip":
                _handle_zip(f)
            elif low_name in TARGET_FILENAMES:
                try:
                    raw = f.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                _handle_text(f.name, raw, str(f))

    return events, scanned_files


def segment_events_by_time_gap(
    events: Iterable[TakeoutEvent],
    *,
    gap_hours: float = 6.0,
) -> list[TakeoutSegment]:
    """Group events by (account, source_client), deduplicate, and split on >= gap_hours silence."""
    grouped: dict[tuple[str, str], list[TakeoutEvent]] = defaultdict(list)
    seen: set[tuple[str, str, str, str]] = set()
    for ev in events:
        sig = (
            ev.account,
            ev.source_client,
            ev.timestamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            fold_tr(ev.prompt)[:80],
        )
        if sig in seen:
            continue
        seen.add(sig)
        grouped[(ev.account, ev.source_client)].append(ev)

    gap = timedelta(hours=gap_hours)
    segments: list[TakeoutSegment] = []

    for (account, src), evs in sorted(grouped.items()):
        evs.sort(key=lambda e: e.timestamp)
        cur: list[TakeoutEvent] = []
        for ev in evs:
            if cur and (ev.timestamp - cur[-1].timestamp) >= gap:
                segments.append(_build_segment(account, src, cur))
                cur = [ev]
            else:
                cur.append(ev)
        if cur:
            segments.append(_build_segment(account, src, cur))

    segments.sort(key=lambda s: s.start_ts)
    return segments


def _build_segment(account: str, source_client: str, evs: list[TakeoutEvent]) -> TakeoutSegment:
    first = evs[0]
    last = evs[-1]
    start_iso = first.timestamp.strftime("%Y-%m-%dT%H:%M:%SZ")
    key = f"{source_client}:{account}:{start_iso}:{fold_tr(first.prompt)[:80]}"
    digest = hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()[:12]
    seg_id = f"takeout:{source_client}:{account.lower()}:{digest}"

    first_prompt = first.prompt.splitlines()[0].strip() if first.prompt else "(no prompt)"
    date_tag = first.timestamp.strftime("%Y-%m-%d")
    title = f"[{date_tag}] {first_prompt[:120]}"

    conv_id = ""
    for e in evs:
        if e.conversation_url:
            conv_id = e.conversation_url.rstrip("/").split("/")[-1]
            break

    return TakeoutSegment(
        segment_id=seg_id,
        source_client=source_client,
        account=account,
        start_ts=first.timestamp,
        end_ts=last.timestamp,
        events=evs,
        title=title,
        conversation_id=conv_id or seg_id,
        source_path=first.source_path,
    )


def _is_substantive_search_query(q: str) -> bool:
    folded = fold_tr(q).strip()
    if len(folded) < 4:
        return False
    if folded in _NOISE_SEARCH_EXACT:
        return False
    # Ignore pure URLs or single short tokens that aren't technical
    if folded.startswith(("http://", "https://", "www.")):
        return False
    tokens = [t for t in re.findall(r"[a-z0-9]+", folded) if len(t) >= 2]
    if not tokens:
        return False
    if len(tokens) == 1 and len(tokens[0]) < 6:
        return False
    # Filter obvious gambling/betting spam
    return not any(
        b in folded
        for b in (
            "bahis",
            "casino",
            "deneme bonusu",
            "slot",
            "bet ",
            "betting",
            "mac izle",
            "selcuksports",
            "justin tv",
        )
    )


def filter_high_signal_search_segments(
    search_segments: list[TakeoutSegment],
    *,
    min_queries_in_session: int = 3,
    min_recurring_days: int = 2,
) -> tuple[list[TakeoutSegment], list[dict[str, Any]]]:
    """Keep only high-signal search research sessions and build recurring topic clusters."""
    # First pass: clean each segment to substantive unique queries & count recurring tokens across days
    token_days: dict[str, set[str]] = defaultdict(set)
    token_examples: dict[str, list[str]] = defaultdict(list)
    cleaned_segments: list[tuple[TakeoutSegment, list[TakeoutEvent]]] = []

    for seg in search_segments:
        seen_q: set[str] = set()
        kept: list[TakeoutEvent] = []
        for ev in seg.events:
            if not _is_substantive_search_query(ev.prompt):
                continue
            fq = fold_tr(ev.prompt)
            if fq in seen_q:
                continue
            seen_q.add(fq)
            kept.append(ev)
            day = ev.timestamp.strftime("%Y-%m-%d")
            for tok in set(re.findall(r"[a-z0-9]{4,}", fq)):
                if tok not in _SEARCH_STOPWORDS and not tok.isdigit():
                    token_days[tok].add(day)
                    if len(token_examples[tok]) < 12:
                        token_examples[tok].append(f"{day}: {ev.prompt[:100]}")
        if kept:
            cleaned_segments.append((seg, kept))

    recurring_tokens = {tok for tok, days in token_days.items() if len(days) >= min_recurring_days}

    high_signal: list[TakeoutSegment] = []
    for seg, kept in cleaned_segments:
        # Keep if multi-step research session (>= min_queries_in_session)
        # OR contains at least 2 queries hitting recurring multi-day research tokens
        rec_hits = sum(
            1
            for ev in kept
            if any(t in recurring_tokens for t in re.findall(r"[a-z0-9]{4,}", fold_tr(ev.prompt)))
        )
        if len(kept) >= min_queries_in_session or rec_hits >= 2:
            date_tag = kept[0].timestamp.strftime("%Y-%m-%d")
            top_toks = Counter(
                t
                for ev in kept
                for t in re.findall(r"[a-z0-9]{4,}", fold_tr(ev.prompt))
                if t not in _SEARCH_STOPWORDS and not t.isdigit()
            ).most_common(4)
            topic_label = ", ".join(t for t, _ in top_toks) if top_toks else kept[0].prompt[:60]
            new_seg = TakeoutSegment(
                segment_id=seg.segment_id,
                source_client="google_search",
                account=seg.account,
                start_ts=kept[0].timestamp,
                end_ts=kept[-1].timestamp,
                events=kept,
                title=f"[{date_tag}] Arama Kümesi ({len(kept)}): {topic_label[:100]}",
                conversation_id=seg.segment_id,
                source_path=seg.source_path,
            )
            high_signal.append(new_seg)

    # Recurring research clusters summary (for digest analysis)
    clusters = [
        {
            "topic": tok,
            "days": len(days),
            "first_day": min(days),
            "last_day": max(days),
            "examples": token_examples[tok][:8],
        }
        for tok, days in sorted(token_days.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        if len(days) >= max(3, min_recurring_days)
    ][:120]

    return high_signal, clusters


def compress_response(text: str, max_chars: int = 260) -> str:
    """Aggressively compress AI response: collapse large code blocks, strip boilerplate, keep core outcome."""
    if not text:
        return ""

    def _collapse_code(m: re.Match[str]) -> str:
        blk = m.group(0)
        lines = blk.splitlines()
        if len(lines) > 6 or len(blk) > 300:
            return f"[kod bloğu: ~{max(1, len(lines) - 2)} satır]"
        return blk

    s = _CODE_BLOCK_RE.sub(_collapse_code, text)
    s = _AI_CLOSER_RE.sub("", s).strip()

    # Keep non-empty meaningful lines, stripping boilerplate openers
    cleaned_lines: list[str] = []
    for ln in s.splitlines():
        ln = _MULTI_WS_RE.sub(" ", ln).strip()
        if not ln:
            continue
        if not cleaned_lines:
            ln = _AI_BOILERPLATE_RE.sub("", ln).strip()
            if not ln:
                continue
        cleaned_lines.append(ln)
        if sum(len(x) for x in cleaned_lines) >= max_chars:
            break

    out = " | ".join(cleaned_lines)
    if len(out) > max_chars:
        out = out[: max_chars - 3].rstrip() + "..."
    return out


def format_segment_for_index(seg: TakeoutSegment, max_chars: int = 28000) -> str:
    """Format a segment cleanly for Mnemik SQLite FTS5 indexing."""
    lines: list[str] = [
        f"Source: {seg.source_client} | Account: {seg.account} | Span: {seg.start_ts.strftime('%Y-%m-%d %H:%M')} -> {seg.end_ts.strftime('%Y-%m-%d %H:%M')} UTC ({len(seg.events)} turns)"
    ]
    total = len(lines[0])
    for ev in seg.events:
        ts_s = ev.timestamp.strftime("%H:%M")
        if seg.source_client == "google_search":
            chunk = f"[{ts_s}] {ev.prompt[:240]}"
        else:
            p = ev.prompt[:600].replace("\n", " ")
            r = compress_response(ev.response, max_chars=450)
            chunk = f"[{ts_s}] U: {p}" + (f"\n  A: {r}" if r else "")
        lines.append(chunk)
        total += len(chunk) + 1
        if total >= max_chars:
            break
    return "\n".join(lines)


def write_compressed_digests(
    ai_segments: list[TakeoutSegment],
    search_clusters: list[dict[str, Any]],
    digest_dir: Path,
    *,
    packet_target_bytes: int = 34000,
) -> dict[str, Any]:
    """Write chronological 30-40KB compressed digest packets for low-token LLM analysis."""
    digest_dir.mkdir(parents=True, exist_ok=True)
    # Clean previous digest files in this directory
    for old in digest_dir.glob("digest_*.md"):
        try:
            old.unlink()
        except OSError:
            pass

    packets: list[str] = []
    cur_buf: list[str] = []
    cur_bytes = 0
    raw_chars = 0
    compressed_chars = 0

    def _flush() -> None:
        nonlocal cur_buf, cur_bytes
        if not cur_buf:
            return
        idx = len(packets) + 1
        out_path = digest_dir / f"digest_{idx:02d}.md"
        content = f"# Takeout Compressed Digest #{idx:02d}\n\n" + "\n".join(cur_buf) + "\n"
        out_path.write_text(content, encoding="utf-8")
        packets.append(str(out_path))
        cur_buf = []
        cur_bytes = 0

    for seg in sorted(ai_segments, key=lambda s: s.start_ts):
        seg_lines = [
            f"## [{seg.start_ts.strftime('%Y-%m-%d %H:%M')}] ({seg.source_client} / {seg.account} / {len(seg.events)}t)"
        ]
        for ev in seg.events:
            raw_chars += len(ev.prompt) + len(ev.response)
            p = _MULTI_WS_RE.sub(" ", ev.prompt.replace("\n", " ")).strip()
            if len(p) > 260:
                p = p[:257] + "..."
            r = compress_response(ev.response, max_chars=210)
            line = f"- **U:** {p}" + (f" → **A:** {r}" if r else "")
            seg_lines.append(line)
        block = "\n".join(seg_lines) + "\n"
        b_len = len(block.encode("utf-8"))
        compressed_chars += len(block)

        if cur_buf and (cur_bytes + b_len) > packet_target_bytes:
            _flush()
        cur_buf.append(block)
        cur_bytes += b_len

    _flush()

    # Write recurring Google Search research clusters
    clusters_path = digest_dir / "search_clusters.md"
    c_lines = ["# High-Signal Recurring Google Search Research Clusters\n"]
    for c in search_clusters:
        c_lines.append(
            f"- **{c['topic']}** ({c['days']} gün, {c['first_day']}..{c['last_day']}): "
            + " ; ".join(c["examples"][:5])
        )
    clusters_path.write_text("\n".join(c_lines) + "\n", encoding="utf-8")

    reduction_pct = round((1.0 - (compressed_chars / raw_chars)) * 100.0, 1) if raw_chars else 0.0
    return {
        "digest_dir": str(digest_dir),
        "packet_count": len(packets),
        "packets": packets,
        "search_clusters_file": str(clusters_path),
        "raw_chars": raw_chars,
        "compressed_chars": compressed_chars,
        "reduction_pct": reduction_pct,
    }


def import_takeout_path(
    store: BrainStore,
    target_path: Path,
    *,
    gap_hours: float = 6.0,
    digest_dir: Path | None = None,
) -> dict[str, Any]:
    """End-to-end idempotent Google Takeout import into Mnemik FTS5 history_items."""
    target = Path(target_path).expanduser().resolve()
    if not target.exists():
        raise FileNotFoundError(f"Takeout path not found: {target}")

    events, scanned_files = discover_and_parse_takeout(target)
    all_segments = segment_events_by_time_gap(events, gap_hours=gap_hours)

    ai_segments = [s for s in all_segments if s.source_client in {"gemini_web", "google_ai_mode"}]
    raw_search_segments = [s for s in all_segments if s.source_client == "google_search"]
    high_signal_search, search_clusters = filter_high_signal_search_segments(raw_search_segments)

    to_index = ai_segments + high_signal_search
    indexed_by_source: dict[str, int] = defaultdict(int)
    updated_by_source: dict[str, int] = defaultdict(int)

    for start in range(0, len(to_index), 64):
        with store.batch():
            for seg in to_index[start : start + 64]:
                body = format_segment_for_index(seg)
                changed = store.upsert_history_item(
                    item_id=seg.segment_id,
                    source_client=seg.source_client,
                    source_root=str(target),
                    conversation_id=seg.conversation_id,
                    title=seg.title,
                    workspace=seg.account,
                    body=body,
                    full_path=seg.source_path,
                    updated_at=seg.end_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                )
                indexed_by_source[seg.source_client] += 1
                if changed:
                    updated_by_source[seg.source_client] += 1

    events_by_source = Counter(e.source_client for e in events)
    report: dict[str, Any] = {
        "target": str(target),
        "scanned_files": len(scanned_files),
        "total_events_parsed": len(events),
        "events_by_source": dict(events_by_source),
        "gap_hours": gap_hours,
        "segments_indexed": sum(indexed_by_source.values()),
        "segments_updated": sum(updated_by_source.values()),
        "indexed_by_source": dict(indexed_by_source),
        "updated_by_source": dict(updated_by_source),
        "search_sessions_total": len(raw_search_segments),
        "search_sessions_kept": len(high_signal_search),
        "recurring_search_clusters": len(search_clusters),
    }

    if digest_dir is not None:
        report["digests"] = write_compressed_digests(ai_segments, search_clusters, Path(digest_dir))

    return report
