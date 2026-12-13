#!/usr/bin/env python3
"""Build a clean, Kindle-friendly EPUB from a newsletter email (HTML) or Markdown.

One issue, from the email or web page HTML:

  python3 build_epub.py --html issue.html \\
    --newsletter "The Marginalian" \\
    --title "How to Bear Your Loneliness" \\
    --date 2026-12-09 \\
    --url "https://example.com/issue" \\
    --out out/Marginalian_2026-12-09.epub

A digest that you (or your agent) wrote in Markdown (needs pandoc):

  python3 build_epub.py --from-markdown digest.md \\
    --newsletter "AI Digest" --title "AI Digest: 5 to 12 December" \\
    --date 2026-12-12 --out out/AIDigest_2026-12-12.epub

Names, authors and title prefixes come from newsletters.json, so every issue of a
newsletter gets the same cover. Optional: --preview DIR writes page PNGs.
"""

from __future__ import annotations

import argparse
import html as htmlmod
import io
import json
import re
import subprocess
import sys
import tempfile
import uuid
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.dammit import EntitySubstitution
from bs4.formatter import XMLFormatter
from PIL import Image, ImageEnhance, ImageOps

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from cover import draw_cover  # noqa: E402

try:
    from langdetect import detect as langdetect_detect
except Exception:  # pragma: no cover
    langdetect_detect = None

MAX_IMAGE_WIDTH = 1600
MIN_IMAGE_PX = 50
DECORATION_PX = 120  # an image this small on both sides is an icon, not content
WORDS_PER_MINUTE = 230
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

ALLOWED_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "blockquote", "pre", "code",
    "em", "strong", "b", "i", "a", "img", "figure", "figcaption",
    "hr", "br", "table", "thead", "tbody", "tfoot", "tr", "th", "td",
    "sub", "sup", "abbr", "cite", "dfn", "span", "div", "section",
}

UNWRAP_TAGS = {
    "font", "center", "article", "main", "header", "footer", "aside",
    "nav", "form", "label", "button", "o:p", "o:smarttagtype",
}

DROP_TAGS = {
    "script", "style", "noscript", "iframe", "object", "embed", "svg",
    "canvas", "form", "input", "select", "textarea", "button", "meta",
    "link", "head", "title", "template", "video", "audio", "source",
    "track", "map", "area",
}

# Standalone blocks that are email/Substack/Mailchimp chrome, not article text.
CRUFT_BLOCK = re.compile(
    r"""^\s*(?:
        (?:note:\s*)?this\ newsletter\ might\ be\ cut\ short.*|
        view\ (?:this\ )?(?:post|email|it|issue)\ (?:on\ the\ web|in\ (?:your\ )?(?:browser|full|app)).*|
        view\ in\ (?:your\ )?browser.*|
        read\ (?:it\ )?(?:in\ (?:the\ )?app|online|in\ (?:your\ )?browser).*|
        if\ (?:a\ friend\ forwarded\ it|this\ email\ (?:is|was)\ cut).*|
        need\ to\ modify\ your\ subscription\?.*|
        (?:click\ )?(?:here\ to\ )?unsubscribe.*|
        unsubscribe(?:\s+here)?|
        manage\ (?:your\ )?(?:subscription|preferences).*|
        update\ your\ (?:email\ )?preferences.*|
        change\ your\ email\ address.*|
        you(?:'re|\ are)\ receiving\ this\ (?:email|because).*|
        this\ email\ was\ sent\ to\ .+|
        sent\ to\ \S+@\S+.*|
        (?:please\ )?do\ not\ reply(?:\ here)?\b.*|
        add\ us\ to\ your\ (?:address\ book|contacts).*|
        forward\ to\ a\ friend.*|
        (?:share|like|comment|restack|repost)(?:\ this(?:\ post|\ email|\ issue)?)?|
        give\ a?\ ?gift\ subscription|
        (?:upgrade|start)(?:\ your)?(?:\ to)?(?:\ paid|\ substack|\ subscription)?|
        become\ a\ (?:paid\ |free\ )?subscriber.*|
        start\ your\ substack.*|
        download\ (?:the\ )?(?:ios|android|substack\ )?app.*|
        open\ in\ (?:the\ )?app|
        get\ the\ (?:substack\ )?app.*|
        listen\ to\ this\ post.*|
        view\ comments.*|
        leave\ a\ comment.*|
        share\ (?:this\ )?(?:post|issue|email)\ on\ .*|
        like\ (?:this\ )?(?:on\ )?(?:facebook|twitter|x|linkedin).*|
        follow\ (?:me|us|tim|on)\s*:?|
        ©\s*\d{4}.*|
        copyright\s+\d{4}.*|
        all\ rights\ reserved\.?|
        no\ longer\ want\ (?:to\ receive|these\ emails).*|
        support\ (?:this|my|our)\ (?:work|newsletter|writing).*|
        donate(?:\ here)?|buy\ me\ a\ coffee|become\ a\ patron
    )\s*$""",
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)

CHROME_HREF = re.compile(
    r"(unsubscribe|list-manage\.com/(?:unsubscribe|profile|vcard|subscribe|track/unsub)|manage-subscription|mailchi\.mp/.+e=|"
    r"utm_campaign=email-button|app-link/post|/action/disable_email|"
    r"facebook\.com/.+(?:share|sharer|dialog)|twitter\.com/intent|"
    r"whatsapp\.com/send|linkedin\.com/share|"
    r"start\s+your\s+substack|upgrade.?to.?paid|"
    r"open\.substack\.com/.+utm_source=email)",
    re.I,
)

CHROME_CLASS = re.compile(
    r"(preheader|preview-text|\bpreview\b|email-icon-button|email-button|"
    r"button-wrapper|share-button|social-icon|foot-btn|email-footer|"
    r"subscription|unsubscribe|header-image|custom-css-email-avatar|"
    r"avatar-|post-footer|pencraft.*button|like-button|(?<!can-)restack|"
    r"video-player-with-background|video-player-preview)",
    re.I,
)

ICON_SRC = re.compile(
    r"(/icon/|lucide|p\.gif(?:\?|$)|/track|pixel|spacer|1x1|"
    r"email.mg\d*\.substack|eotrx\.substackcdn|"
    r"l_play_button|start.?your.?substack|social.?icon)",
    re.I,
)

ADDRESS_RE = re.compile(
    r"\b(?:p(?:ost)?\s*o(?:ffice)?\s*box|pmb)\b|"
    r"\b\d{1,5}\s+\w+.{0,60}(?:street|st\.|avenue|ave\.|road|rd\.|blvd|drive|dr\.|"
    r"lane|ln\.|way|suite|ste\.).{0,80}(?:united states|usa|[A-Z]{2}\s+\d{5})",
    re.I,
)

new_tag = BeautifulSoup("", "lxml").new_tag

INVISIBLES = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad\u034f\u2800\u2063\u180e\u200e\u200f]+")
MULTI_WS = re.compile(r"[ \t\u00a0\u2007\u202f\u2009]{2,}")
TRACKING_QUERY = re.compile(r"^(utm_|mc_|mkt_tok|e=$|c=$|fbclid|gclid|igshid)", re.I)

STYLESHEET = """/* The reader owns typeface, size, line spacing and alignment: body sets none of them.
   Everything else is relative to the size that the reader chose. */

body { margin: 0; padding: 0; widows: 2; orphans: 2; }

h1, h2, h3, h4, h5, h6 {
  font-weight: bold;
  line-height: 1.25;
  text-align: left;
  text-indent: 0;
  hyphens: none;
  -webkit-hyphens: none;
  page-break-after: avoid;
  break-after: avoid;
  page-break-inside: avoid;
  break-inside: avoid;
  margin: 1.6em 0 0.5em 0;
}
h1 { font-size: 1.5em; margin-top: 0; }
h2 { font-size: 1.25em; }
h3 { font-size: 1.1em; }
h4, h5, h6 { font-size: 1em; }
h1.article { page-break-before: always; break-before: page; }

p { margin: 0 0 0.8em 0; text-indent: 0; }
li { margin: 0 0 0.5em 0; }
ul, ol { margin: 0.6em 0 1em 1.4em; padding: 0; }

/* Upright, not italic: long italic quotes tire the eyes on e-ink */
blockquote {
  margin: 1.1em 0 1.1em 0.4em;
  padding: 0 0 0 0.9em;
  border-left: 0.2em solid #555555;
}

pre, code { font-size: 0.95em; }
pre { margin: 1em 0; white-space: pre-wrap; }

img { max-width: 100%; height: auto; }
figure {
  margin: 1.2em 0;
  text-align: center;
  page-break-inside: avoid;
  break-inside: avoid;
}
figure img.wide { width: 100%; }
figure img.tall { width: 62%; }
figure img.small { width: 40%; }
figcaption { font-size: 0.85em; line-height: 1.35; text-align: center; margin: 0.5em 0 0 0; }

a { color: inherit; text-decoration: underline; }

hr { border: none; border-top: 0.12em solid #333333; width: 25%; margin: 1.6em auto; }

table { border-collapse: collapse; width: 100%; margin: 1em 0; }
th, td { border: 1px solid #555555; padding: 0.3em 0.45em; vertical-align: top; text-align: left; }

p.numeral {
  text-align: center;
  font-weight: bold;
  margin: 1em 0 0.5em 0;
  page-break-after: avoid;
  break-after: avoid;
}

.opening { margin: 0 0 1.8em 0; }
.opening .newsletter { font-weight: bold; margin: 0 0 0.5em 0; text-align: left; }
.opening h1 { font-size: 1.6em; line-height: 1.2; margin: 0 0 0.5em 0; }
.opening .deck { font-size: 1.1em; font-style: italic; margin: 0 0 0.6em 0; text-align: left; }
.opening .meta { margin: 0; text-align: left; }
.opening .in-this-issue { font-weight: bold; margin: 1.6em 0 0.5em 0; }
.opening ol { margin-top: 0; }
.read-online { margin: 2em 0 0 0; text-align: center; }
"""

# A Kindle Scribe page: 3:4 screen, 157 mm wide
PREVIEW_CSS = """
@page { size: 157mm 210mm; margin: 14mm 13mm 14mm 13mm; }
body { font-family: "Literata", Georgia, serif; font-size: 12.5pt; line-height: 1.45; color: #000; }
"""

UI_TEXT = {
    "en": {"in_issue": "In this issue", "online": "Read on the web", "minutes": "min read",
           "months": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()},
    "pt": {"in_issue": "Nesta edição", "online": "Ler na web", "minutes": "min de leitura",
           "months": "jan fev mar abr mai jun jul ago set out nov dez".split()},
}

CONTAINER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def newsletter_entry(name: str) -> dict:
    """Find the standard name and author, so that every issue gets the same cover."""
    key = " ".join(name.lower().split())
    for entry in load_json(HERE / "newsletters.json").get("newsletters", []):
        if key and key in entry.get("match", []):
            return entry
    return {}


def short_date(iso: str, ui: dict) -> str:
    year, month, day = iso.split("-")
    return f"{int(day)} {ui['months'][int(month) - 1]} {year}"


def reading_minutes(text: str) -> int:
    return max(1, round(len(text.split()) / WORDS_PER_MINUTE))


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def markdown_to_html(path: Path) -> str:
    proc = subprocess.run(
        ["pandoc", "-f", "markdown", "-t", "html", "--wrap=none", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout


def strip_invisibles(text: str) -> str:
    text = INVISIBLES.sub("", text)
    text = text.replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    text = MULTI_WS.sub(" ", text)
    return text


def format_date(value: str | None) -> str:
    if not value:
        return ""
    value = value.strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%SZ",
                "%d %B %Y", "%B %d, %Y", "%d/%m/%Y"):
        try:
            d = datetime.strptime(value[:19].replace("Z", ""), fmt.replace("T%H:%M:%SZ", "T%H:%M:%S") if "T" in fmt else fmt)
            return d.strftime("%-d %B %Y")
        except ValueError:
            continue
    return value


def iso_date(value: str | None) -> str:
    if not value:
        return date.today().isoformat()
    value = value.strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", value)
    if m:
        return m.group(1)
    try:
        return datetime.strptime(format_date(value), "%d %B %Y").strftime("%Y-%m-%d")
    except Exception:
        return date.today().isoformat()


def detect_language(text: str, fallback: str = "en") -> str:
    sample = re.sub(r"\s+", " ", text or "").strip()[:4000]
    if not sample or langdetect_detect is None:
        return fallback
    try:
        lang = langdetect_detect(sample)
        if lang and re.fullmatch(r"[a-z]{2,3}", lang):
            return lang
    except Exception:
        pass
    return fallback


def clean_url(url: str | None, base: str | None = None) -> str:
    if not url:
        return ""
    url = url.strip()
    if url.startswith("mailto:") or url.startswith("tel:"):
        return url
    if base and not url.startswith(("http://", "https://", "data:", "cid:", "#")):
        url = urljoin(base, url)
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https"):
        q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
             if not TRACKING_QUERY.match(k)]
        parsed = parsed._replace(query=urlencode(q), fragment="")
        url = urlunparse(parsed)
        url = decode_wrapped_url(url)
    return url


def decode_wrapped_url(url: str) -> str:
    """Unwrap common newsletter click-trackers when the dest is in the path."""
    host = urlparse(url).hostname or ""
    if any(h in host for h in ("fourhourmail.com", "click.convertkit-mail", "convertkit-mail.com")) or "/track/click" in url:
        tail = urlparse(url).path.rstrip("/").split("/")[-1]
        if tail and len(tail) > 16:
            import base64
            try:
                pad = tail + "=" * (-len(tail) % 4)
                dest = base64.urlsafe_b64decode(pad.encode()).decode("utf-8", "ignore")
                if dest.startswith(("http://", "https://")):
                    return dest
            except Exception:
                pass
    return url


def is_hidden(el: Tag) -> bool:
    style = (el.get("style") or "").lower().replace(" ", "")
    if "display:none" in style or "visibility:hidden" in style:
        return True
    if "max-height:0" in style or "max-height:0px" in style:
        return True
    if ("height:0" in style or "height:0px" in style or "height:1px" in style) and (
        "overflow:hidden" in style or "font-size:0" in style or "line-height:0" in style
    ):
        return True
    if el.has_attr("hidden"):
        return True
    cls = " ".join(el.get("class") or []).lower()
    if "preview-text" in cls or "preheader" in cls or cls == "preview":
        return True
    aria = el.get("aria-hidden")
    if aria and aria.lower() == "true" and not el.find("img"):
        return True
    return False


def is_layout_table(table: Tag) -> bool:
    role = (table.get("role") or table.get("data-role") or "").lower()
    if role == "presentation":
        return True
    if table.find("th"):
        return False
    if table.find("table"):
        return True
    rows = table.find_all("tr")
    if not rows:
        return True
    max_cols = 0
    textish = 0
    for tr in rows:
        cells = tr.find_all(["td", "th"], recursive=False)
        max_cols = max(max_cols, len(cells))
        for c in cells:
            if c.get_text(" ", strip=True):
                textish += 1
    if max_cols <= 1:
        return True
    # Typical 2-col email header (logo | nav) still layout
    if max_cols <= 3 and len(rows) <= 4 and table.find("img"):
        return True
    # Lots of presentational attributes, no real grid of text
    if table.get("data-cellpadding") or table.get("cellpadding") is not None:
        if textish <= 3:
            return True
    return False


def unwrap_layout_tables(soup: Tag) -> None:
    safety = 0
    while safety < 400:
        safety += 1
        tables = [t for t in soup.find_all("table") if is_layout_table(t)]
        if not tables:
            break
        # deepest first
        tables.sort(key=lambda t: len(list(t.parents)), reverse=True)
        table = tables[0]
        parent = table.parent
        if parent is None:
            table.decompose()
            continue
        for cell in table.find_all(["td", "th"]):
            cell.insert_before(NavigableString(" "))
            cell.unwrap()
        for tr in table.find_all("tr"):
            tr.unwrap()
        for name in ("thead", "tbody", "tfoot", "colgroup", "col", "caption"):
            for x in table.find_all(name):
                x.unwrap()
        table.unwrap()


def text_of(el: Tag) -> str:
    return strip_invisibles(" ".join(el.get_text(" ", strip=True).split()))


def is_cruft_block(el: Tag) -> bool:
    cls = " ".join(el.get("class") or [])
    if cls and CHROME_CLASS.search(cls):
        # Keep a real figure that happens to sit in a wrapper; drop chrome widgets
        if el.name in {"p", "div", "span", "td", "section", "table", "a", "h1", "h2"}:
            if not (el.name in {"p", "div"} and el.find("img") and len(text_of(el)) > 80):
                return True
    href = el.get("href") or ""
    if el.name == "a" and CHROME_HREF.search(href):
        label = text_of(el)
        if len(label) < 80:
            return True
    text = text_of(el)
    if not text:
        return False
    if len(text) < 500 and CRUFT_BLOCK.match(text):
        return True
    if len(text) < 280 and ADDRESS_RE.search(text) and not el.find("h1"):
        return True
    # Paragraphs that are mostly chrome links (Mailchimp intro)
    if el.name in {"p", "div", "td", "span"} and len(text) < 900:
        links = el.find_all("a")
        if len(links) >= 2:
            chrome = 0
            for a in links:
                blob = (text_of(a) + " " + (a.get("href") or "")).lower()
                if CHROME_HREF.search(blob) or CRUFT_BLOCK.match(text_of(a) or "x"):
                    chrome += 1
                elif any(k in blob for k in (
                    "unsubscribe", "subscribe", "view it in full", "view in browser",
                    "change your email", "mailchi.mp", "list-manage.com/unsubscribe", "list-manage.com/profile", "forward to a friend",
                    "facebook.com", "like this", "read online",
                )):
                    chrome += 1
            if chrome >= 2 and chrome >= max(2, int(0.5 * len(links))):
                return True
    return False


def drop_chrome(soup: Tag) -> None:
    for el in list(soup.find_all(True)):
        if el.decomposed or el.parent is None:
            continue
        if is_hidden(el):
            el.decompose()
            continue
        if el.name in DROP_TAGS:
            el.decompose()
            continue
        if el.name == "img" and re.search(r"header-?image|masthead|logo", el.get("id") or "", re.I):
            el.decompose()  # newsletter masthead logo (e.g. Mailchimp #headerImage)
            continue
        if is_cruft_block(el):
            el.decompose()


def prefer_container(soup: BeautifulSoup) -> Tag:
    body = soup.body or soup
    # Mailchimp digests (The Marginalian): several articles live in one body cell.
    # Readability-style extraction drops their titles, which truncates the issue.
    cells = body.select("td.bodyContent")
    if len(cells) == 1 and len(text_of(cells[0])) >= 0.6 * len(text_of(body)):
        return cells[0]
    # Substack: the post itself, without the header, paywall box and page footer
    posts = body.select("div.body.markup")
    if len(posts) == 1 and len(text_of(posts[0])) > 400:
        return posts[0]
    candidates: list[Tag] = []
    for sel in (
        "article",
        ".post",
        ".post-content",
        ".body-content",
        ".email-body-content",
        ".email .email-body",
        "div.email",
        "[role=main]",
        "main",
        ".message-body",
        ".mcnTextContent",
        "#bodyTable",
        ".issue",
        ".content",
    ):
        try:
            found = body.select(sel)
        except Exception:
            found = []
        candidates.extend(found)
    # uniqueness
    uniq: list[Tag] = []
    seen = set()
    for c in candidates:
        i = id(c)
        if i not in seen:
            seen.add(i)
            uniq.append(c)

    def score(el: Tag) -> int:
        t = text_of(el)
        imgs = 0
        for img in el.find_all("img"):
            w = _attr_px(img.get("width"))
            h = _attr_px(img.get("height"))
            src = img.get("src") or ""
            if ICON_SRC.search(src):
                continue
            if (w and w < MIN_IMAGE_PX) or (h and h < MIN_IMAGE_PX):
                continue
            imgs += 1
        return len(t) + imgs * 400

    body_score = score(body)
    best = body
    best_s = body_score
    for c in uniq:
        s = score(c)
        # Prefer a tighter container if it keeps most of the text
        if s >= best_s * 0.72 and (s > best_s or len(text_of(c)) > 400 and c is not body):
            # Avoid tiny “preview” boxes
            if len(text_of(c)) >= min(800, int(0.55 * len(text_of(body))) or 0):
                best, best_s = c, s
    # Try readability / trafilatura as additional votes, but only if substantial
    html = str(soup)
    try:
        from readability import Document
        doc = Document(html)
        rhtml = doc.summary(html_partial=True)
        rsoup = BeautifulSoup(rhtml, "lxml")
        rroot = rsoup.body or rsoup
        rs = score(rroot)
        if rs > best_s * 0.85 and len(text_of(rroot)) > 600:
            # Merge: if readability dropped all images but we have them, keep ours
            if rroot.find("img") or not best.find("img"):
                best, best_s = rroot, rs
    except Exception as exc:
        log(f"readability skipped: {exc}")
    try:
        import trafilatura
        extracted = trafilatura.extract(
            html,
            include_images=True,
            include_tables=True,
            include_comments=False,
            output_format="html",
            favor_recall=True,
        )
        if extracted:
            tsoup = BeautifulSoup(extracted, "lxml")
            troot = tsoup.body or tsoup
            ts = score(troot)
            if ts > best_s * 1.05 and len(text_of(troot)) > 600:
                if troot.find("img") or not best.find("img"):
                    best, best_s = troot, ts
    except Exception as exc:
        log(f"trafilatura skipped: {exc}")
    return best


def _attr_px(value) -> int | None:
    if value is None or value == "":
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", str(value))
    if not m:
        return None
    return int(float(m.group(1)))


def style_px(style: str, prop: str) -> int | None:
    m = re.search(rf"{prop}\s*:\s*(\d+(?:\.\d+)?)px", style or "", re.I)
    if not m:
        return None
    return int(float(m.group(1)))


def first_existing(*values) -> str:
    for v in values:
        if v:
            return str(v)
    return ""


def process_images(root: Tag, workdir: Path, base_url: str | None, session: requests.Session) -> list[Path]:
    img_dir = workdir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    index = 0
    for img in list(root.find_all("img")):
        src = first_existing(img.get("src"), img.get("data-src"), img.get("data-lazy-src"))
        cls = " ".join(img.get("class") or []).lower()
        alt = strip_invisibles(img.get("alt") or "")
        w = _attr_px(img.get("width")) or style_px(img.get("style") or "", "width")
        h = _attr_px(img.get("height")) or style_px(img.get("style") or "", "height")
        if "header-image" in cls or "avatar" in cls or "icon" in cls:
            img.decompose()
            continue
        if ICON_SRC.search(src) or ICON_SRC.search(alt):
            img.decompose()
            continue
        if (w and w < MIN_IMAGE_PX) or (h and h < MIN_IMAGE_PX):
            img.decompose()
            continue
        if w and h and h < 160 and w / max(h, 1) >= 4.5:
            # wide short banner / logo
            img.decompose()
            continue
        if src.startswith("cid:"):
            log(f"skipping cid image: {src}")
            img.decompose()
            continue
        raw, fname_hint = fetch_image_bytes(src, base_url, session)
        if not raw:
            img.decompose()
            continue
        try:
            path, width, height = normalize_image(raw, img_dir, index, fname_hint)
        except Exception as exc:
            log(f"image skipped ({exc}): {src[:120]}")
            img.decompose()
            continue
        # Quote marks, spacers and icons that interrupt the text
        if width < MIN_IMAGE_PX or height < MIN_IMAGE_PX or max(width, height) < DECORATION_PX:
            path.unlink(missing_ok=True)
            img.decompose()
            continue
        if height < 160 and width / max(height, 1) >= 4.5:
            path.unlink(missing_ok=True)
            img.decompose()
            continue
        index += 1
        saved.append(path)
        # Rebuild a clean <img>; the class sets its width on the page
        caption = nearby_caption(img)
        new = new_tag("img")
        new["src"] = f"../images/{path.name}"
        new["alt"] = alt
        new["class"] = "small" if width < 300 else "wide" if width >= height * 1.1 else "tall"
        img.replace_with(new)
        if caption is not None:
            fig = new_tag("figure")
            new.replace_with(fig)
            fig.append(new)
            caption.name = "figcaption"
            caption.attrs = {}
            fig.append(caption.extract())
    unwrap_image_only_links(root)
    return saved


def unwrap_image_only_links(root: Tag) -> None:
    """Drop tracking wrappers around content images; keep the image itself."""
    for a in list(root.find_all("a")):
        if a.decomposed or a.parent is None:
            continue
        kids = [c for c in a.children if not (isinstance(c, NavigableString) and not str(c).strip())]
        if len(kids) == 1 and getattr(kids[0], "name", None) in {"img", "figure"}:
            a.unwrap()


def nearby_caption(img: Tag) -> Tag | None:
    """Return the caption element that follows this image, never another image's caption."""
    if img.find_parent("figure"):
        return None  # the figure already holds its own caption
    anchor: Tag = img
    while anchor.parent is not None and anchor.parent.name in {"a", "p", "div", "span"}:
        if text_of(anchor.parent) or len(anchor.parent.find_all("img")) != 1:
            break
        anchor = anchor.parent
    nxt = anchor.find_next_sibling()
    if nxt is None or nxt.name not in {"p", "div", "span", "figcaption"} or nxt.find("img"):
        return None
    between = anchor.next_sibling
    while between is not None and between is not nxt:
        if str(between).strip():
            return None
        between = between.next_sibling
    cls = " ".join(nxt.get("class") or []).lower()
    if (nxt.name == "figcaption" or "caption" in cls) and 0 < len(text_of(nxt)) < 400:
        return nxt
    return None


def fetch_image_bytes(src: str, base_url: str | None, session: requests.Session) -> tuple[bytes | None, str]:
    if src.startswith("data:"):
        import base64
        try:
            header, data = src.split(",", 1)
            raw = base64.b64decode(data)
            ext = "png" if "png" in header else "jpg" if "jpeg" in header or "jpg" in header else "img"
            return raw, f"inline.{ext}"
        except Exception:
            return None, ""
    url = clean_url(src, base_url)
    if not url.startswith(("http://", "https://")):
        return None, ""
    try:
        r = session.get(url, timeout=25, stream=True)
        r.raise_for_status()
        raw = r.content
        if len(raw) < 80 or len(raw) > 15_000_000:
            return None, ""
        name = Path(urlparse(url).path).name or "image"
        return raw, name
    except Exception as exc:
        log(f"download failed: {url[:140]} ({exc})")
        return None, ""


def normalize_image(raw: bytes, dest_dir: Path, index: int, hint: str) -> tuple[Path, int, int]:
    im = Image.open(io.BytesIO(raw))
    im = ImageOps.exif_transpose(im)
    # first frame only
    if getattr(im, "n_frames", 1) > 1:
        im.seek(0)
        im = im.copy()
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        im = bg.convert("RGB")
    elif im.mode != "RGB":
        im = im.convert("RGB")
    w, h = im.size
    if w > MAX_IMAGE_WIDTH:
        nh = max(1, round(h * (MAX_IMAGE_WIDTH / w)))
        im = im.resize((MAX_IMAGE_WIDTH, nh), Image.Resampling.LANCZOS)
        w, h = im.size
    # mild contrast so photos stay readable on e-ink, without flattening to grey
    im = ImageEnhance.Contrast(im).enhance(1.08)
    im = ImageEnhance.Sharpness(im).enhance(1.05)
    path = dest_dir / f"img-{index:03d}.jpg"
    im.save(path, format="JPEG", quality=85, optimize=True)
    return path, w, h


def semantic_cleanup(root: Tag) -> None:
    # unwrap <picture>
    for pic in list(root.find_all("picture")):
        pic.unwrap()
    # b/i → strong/em
    for b in list(root.find_all("b")):
        b.name = "strong"
    for i in list(root.find_all("i")):
        i.name = "em"
    # drop or unwrap disallowed
    for el in list(root.find_all(True)):
        if el.decomposed:
            continue
        name = el.name.lower() if el.name else ""
        if name in UNWRAP_TAGS or name not in ALLOWED_TAGS:
            if name in {"script", "style"} or name in DROP_TAGS:
                el.decompose()
            else:
                el.unwrap()
    # attributes: keep only useful ones
    for el in list(root.find_all(True)):
        keep = {}
        if el.name == "a":
            href = clean_url(el.get("href"))
            if href and not href.startswith("javascript:"):
                keep["href"] = href
        elif el.name == "img":
            if el.get("src"):
                keep["src"] = el["src"]
            keep["alt"] = el.get("alt") or ""
            if el.get("class"):
                keep["class"] = el["class"]
        elif el.name in {"th", "td"}:
            if el.get("colspan"):
                keep["colspan"] = el["colspan"]
            if el.get("rowspan"):
                keep["rowspan"] = el["rowspan"]
        elif el.name in {"h1", "h2", "h3", "h4", "h5", "h6"} and el.get("id"):
            keep["id"] = el["id"]
        el.attrs = keep
    # unwrap empty spans/divs/sections
    changed = True
    while changed:
        changed = False
        for el in list(root.find_all(["span", "div", "section"])):
            if el.decomposed:
                continue
            # if only one block child, or purely inline wrapper
            if el.name == "span":
                el.unwrap()
                changed = True
                continue
            # drop empty wrappers
            if not text_of(el) and not el.find("img") and not el.find("hr"):
                el.decompose()
                changed = True
                continue
            # unwrap div/section always to flatten email wrappers
            el.unwrap()
            changed = True
    # merge redundant whitespace in text nodes; drop empty paragraphs
    for el in list(root.find_all(["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "figcaption", "blockquote"])):
        if el.decomposed:
            continue
        # clean text nodes
        for node in el.find_all(string=True):
            cleaned = strip_invisibles(str(node))
            if cleaned != str(node):
                node.replace_with(cleaned)
        if not text_of(el) and not el.find("img"):
            el.decompose()
    # drop leftover empty headings that repeat later title
    # drop consecutive <br>
    for br in list(root.find_all("br")):
        nxt = br.next_sibling
        if nxt and getattr(nxt, "name", None) == "br":
            br.decompose()
    # drop empty tables after flattening leftovers
    for table in list(root.find_all("table")):
        if not text_of(table) and not table.find("img"):
            table.decompose()


def wrap_loose_text(root: Tag) -> None:
    """Wrap bare text and inline runs that sit directly under body into <p>."""
    inline = {"em", "strong", "a", "br", "img", "code", "abbr", "cite", "sub", "sup", "span"}
    block = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li",
             "blockquote", "pre", "figure", "figcaption", "hr", "table",
             "thead", "tbody", "tr", "th", "td", "section"}
    children = list(root.children)
    bucket: list = []

    def flush():
        nonlocal bucket
        if not bucket:
            return
        # ignore pure whitespace
        if all(isinstance(x, NavigableString) and not str(x).strip() for x in bucket):
            bucket = []
            return
        p = new_tag("p")
        bucket[0].insert_before(p)
        for x in bucket:
            p.append(x)
        bucket = []

    for child in children:
        if isinstance(child, NavigableString):
            if str(child).strip():
                bucket.append(child)
            else:
                continue
        elif getattr(child, "name", None) in inline:
            bucket.append(child)
        else:
            flush()
    flush()


def preprocess_html(html: str) -> str:
    """Strip comments, Outlook conditionals, and leftover MSO debris."""
    html = re.sub(r"<!--\[if[^\]]*\]>.*?<!\[endif\]-->", "", html, flags=re.I | re.S)
    html = re.sub(r"<!\[if[^\]]*\]>.*?<!\[endif\]>", "", html, flags=re.I | re.S)
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    html = re.sub(r"<!\[endif\]-->", "", html, flags=re.I)
    html = re.sub(r"<!\[endif\]>", "", html, flags=re.I)
    html = re.sub(r"<!--\[if[^\]]*\]>", "", html, flags=re.I)
    html = re.sub(r"<!\[if[^\]]*\]>", "", html, flags=re.I)
    return html


def drop_mso_debris(root: Tag) -> None:
    for el in list(root.find_all(string=True)):
        s = str(el)
        cleaned = re.sub(r"\[if[^\]]*\]>", "", s, flags=re.I)
        cleaned = re.sub(r"<!\[endif\]-->?", "", cleaned, flags=re.I)
        if cleaned != s:
            el.replace_with(cleaned if cleaned.strip() else "")
    for el in list(root.find_all(["p", "div", "span"])):
        if el.decomposed:
            continue
        t = text_of(el)
        if (re.match(r"^\[if\b", t, re.I) or t in {"[endif]", ""}) and not el.find("img") and len(t) < 80:
            el.decompose()


def trim_trailing_cruft(root: Tag) -> None:
    """Peel footer chrome off the end of the document."""
    footer_heads = {
        "podcasts", "read tim's books", "read tim’s books", "follow tim",
        "follow me", "follow us", "share this", "get the app",
    }
    while True:
        children = [c for c in list(root.children) if isinstance(c, Tag)]
        if not children:
            break
        last = children[-1]
        t = text_of(last)
        low = t.lower().rstrip(".:!?")
        if last.name in {"h1", "h2", "h3", "h4"} and low in footer_heads:
            last.decompose()
            continue
        if is_cruft_block(last) or (not t and not last.find("img")):
            last.decompose()
            continue
        if last.name == "figure" and t.lower().startswith("read tim"):
            last.decompose()
            continue
        if last.name in {"p", "div", "h3", "h2"} and (
            "no longer want" in low or ADDRESS_RE.search(t) or low in footer_heads
        ):
            last.decompose()
            continue
        if last.name in {"p", "div", "figure"} and last.find("img") and len(t) < 40:
            img = last.find("img")
            alt = (img.get("alt") or "").lower() if img else ""
            if any(k in alt for k in ("podcast", "books", "follow", "shop", "store", "logo")):
                last.decompose()
                continue
        break


def extract_and_clean(html: str, already_clean: bool, base_url: str | None,
                      workdir: Path) -> tuple[BeautifulSoup, list[Path]]:
    html = preprocess_html(html)
    # lxml can wrap a fragment in <html><body>
    soup = BeautifulSoup(html, "lxml")
    for pic in list(soup.find_all("picture")):
        pic.unwrap()
    if already_clean:
        root_src = soup.body or soup
        root_html = root_src.decode_contents() if hasattr(root_src, "decode_contents") else str(root_src)
        root_soup = BeautifulSoup(f"<div id='__root'>{root_html}</div>", "lxml")
        root = root_soup.find(id="__root") or (root_soup.body or root_soup)
    else:
        drop_chrome(soup.body or soup)
        container = prefer_container(soup)
        # work on a clone so we don't mutate unexpected parents
        frag = BeautifulSoup("<div id='__root'></div>", "lxml")
        root = frag.find(id="__root")
        # container may be the original body; copy children
        if container.name in {"html"}:
            container = container.body or container
        for child in list(container.children):
            root.append(child)
        unwrap_layout_tables(root)
        drop_chrome(root)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"})
    images = process_images(root, workdir, base_url, session)
    wrap_loose_text(root)
    semantic_cleanup(root)
    wrap_loose_text(root)
    semantic_cleanup(root)
    # final chrome sweep on leftover short paragraphs
    drop_chrome(root)
    semantic_cleanup(root)
    drop_mso_debris(root)
    unwrap_stray_table_parts(root)
    wrap_loose_text(root)
    drop_known_intros(root)
    cut_from_footer_marker(root)
    trim_trailing_cruft(root)
    return root, images


FOOTER_START = re.compile(
    r"forwarded this (?:message|email)\?|"
    r"^sign up here\b|"
    r"^below is the .{0,60}for paid subscribers|"
    r"^continue reading this post for free|^claim my free post|"
    r"join millions of monthly readers|"
    r"listen to .{0,60}podcast|"
    r"read tim['’]?s books|"
    r"no longer want these emails|"
    r"^donating\s*=\s*loving$|"
    r"^every month, i spend hundreds of hours",
    re.I,
)

MARGINALIAN_INTRO = re.compile(
    r"^hello\b.{0,120}!\s*this is the .{0,40}(?:edition|digest) of the marginalian", re.I | re.S
)


def unwrap_stray_table_parts(root: Tag) -> None:
    """Unwrap tr/td/tbody left without a parent table (lxml fragment debris)."""
    for el in list(root.find_all(["tbody", "thead", "tfoot", "tr", "td", "th"])):
        if el.decomposed or el.parent is None:
            continue
        if el.find_parent("table") is None:
            el.unwrap()


def drop_known_intros(root: Tag) -> None:
    for el in list(root.find_all(["h1", "h2", "h3", "p", "div"])):
        if el.decomposed or el.parent is None:
            continue
        txt = text_of(el)
        if txt and len(txt) < 1500 and MARGINALIAN_INTRO.search(txt):
            prev = el.find_previous_sibling()
            el.decompose()
            # masthead logo image right before the greeting
            if prev is not None and prev.name == "img" and not text_of(prev):
                prev.decompose()


def cut_from_footer_marker(root: Tag) -> None:
    """Drop promo/signup/store footer once the issue itself has ended."""
    children = [c for c in list(root.children) if isinstance(c, Tag)]
    # Marginalian digests repeat a "donating=loving" block between articles.
    # Drop each block up to the next real (non-ALL-CAPS) h1 article title
    # instead of cutting the rest of the issue; cut at the final one.
    donate_re = re.compile(r"^donating\s*=\s*loving$", re.I)
    i = 0
    while i < len(children):
        if donate_re.search(text_of(children[i])):
            j = i + 1
            while j < len(children) and children[j].name != "h1":
                j += 1
            if j < len(children):
                ht = text_of(children[j])
                if ht and not ht.isupper():
                    for el in children[i:j]:
                        el.decompose()
                    children = children[:i] + children[j:]
                    continue
        i += 1
    cut = None
    for i, el in enumerate(children):
        txt = text_of(el)
        if txt and len(txt) < 400 and FOOTER_START.search(txt) and i >= 3:
            cut = i
            break
    if cut is None:
        return
    for el in children[cut:]:
        el.decompose()


def heading_ids(root: Tag) -> list[tuple[str, str, str]]:
    out = []
    used = set()
    for i, h in enumerate(root.find_all(["h1", "h2", "h3"]), 1):
        text = text_of(h)
        if not text:
            continue
        hid = h.get("id") or re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or f"h-{i}"
        if hid in used:
            hid = f"{hid}-{i}"
        used.add(hid)
        h["id"] = hid
        out.append((h.name, hid, text))
    return out


def xml_escape(s: str) -> str:
    return htmlmod.escape(s or "", quote=True)


XML_OUT = XMLFormatter(entity_substitution=EntitySubstitution.substitute_xml)


def inner_xhtml(root: Tag) -> str:
    parts = []
    for child in root.children:
        if isinstance(child, NavigableString):
            t = str(child).strip()
            if t:
                parts.append(f"<p>{xml_escape(t)}</p>")
        elif isinstance(child, Tag):
            parts.append(child.decode(formatter=XML_OUT))
    html = "\n".join(parts)
    # already-clean fragment might still include a wrapping html/body
    return html


def xhtml_page(title: str, lang: str, body: str, css_href: str = "../styles/stylesheet.css") -> str:
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<!DOCTYPE html>\n"
        f"<html xmlns=\"http://www.w3.org/1999/xhtml\" "
        f"xmlns:epub=\"http://www.idpf.org/2007/ops\" lang=\"{xml_escape(lang)}\" xml:lang=\"{xml_escape(lang)}\">\n"
        "<head>\n"
        "  <meta charset=\"utf-8\"/>\n"
        f"  <title>{xml_escape(title)}</title>\n"
        f"  <link rel=\"stylesheet\" type=\"text/css\" href=\"{css_href}\"/>\n"
        "</head>\n"
        f"<body>\n{body}\n</body>\n"
        "</html>\n"
    )


def opening_html(newsletter: str, title: str, deck: str, meta: str,
                 articles: list[tuple[str, str]], ui: dict) -> str:
    """Compact heading above the text, so that reading starts on the first page."""
    bits = ['<section class="opening">']
    if newsletter:
        bits.append(f'<p class="newsletter">{xml_escape(newsletter)}</p>')
    bits.append(f'<h1 id="start">{xml_escape(title)}</h1>')
    if deck:
        bits.append(f'<p class="deck">{xml_escape(deck)}</p>')
    if meta:
        bits.append(f'<p class="meta">{xml_escape(meta)}</p>')
    if articles:
        bits.append(f'<p class="in-this-issue">{ui["in_issue"]}</p>')
        bits.append("<ol>")
        bits.extend(f'<li><a href="#{xml_escape(hid)}">{xml_escape(text)}</a></li>' for hid, text in articles)
        bits.append("</ol>")
    bits.append("</section>")
    return "\n".join(bits)


def polish(root: Tag) -> None:
    """Last pass on structure: what makes the page comfortable to read."""
    for a in list(root.find_all("a")):  # "(Click here to share on X.)"
        if a.parent is not None and re.search(r"//(?:ctt\.ec|clicktotweet\.com)/", a.get("href") or ""):
            before, after = a.previous_sibling, a.next_sibling
            if isinstance(before, NavigableString) and isinstance(after, NavigableString) \
                    and before.rstrip().endswith("(") and re.match(r"\s*\.?\)", after):
                before.replace_with(before.rstrip()[:-1])
                after.replace_with(re.sub(r"^\s*\.?\)", "", after))
            a.decompose()
    for h in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        for el in list(h.find_all(["a", "strong"])):
            el.unwrap()  # an underlined link is hard to read as a heading
        while h.parent is not None and h.parent.name in {"em", "strong", "a", "p"}:
            h.parent.unwrap()  # emails put headings inside inline tags, which is not valid
    wrap_loose_text(root)
    unwrap_image_only_links(root)
    for p in list(root.find_all("p")):
        split_at_double_break(p)
    for p in list(root.find_all("p")):
        imgs = p.find_all("img")
        if imgs and not text_of(p) and p.find_parent(["figure", "li", "td"]) is None:
            for img in imgs:
                fig = new_tag("figure")
                p.insert_before(fig)
                fig.append(img.extract())
            p.decompose()
        elif re.fullmatch(r"[IVX]{1,5}\.?", text_of(p)):
            p["class"] = "numeral"
    for fig in list(root.find_all("figure")):
        if not fig.find("img") and not text_of(fig):
            fig.decompose()


def split_at_double_break(p: Tag) -> None:
    """Two line breaks mean a new paragraph."""
    for br in list(p.find_all("br", recursive=False)):
        if br.parent is not p:
            continue
        run = [br]
        nxt = br.next_sibling
        while nxt is not None and (getattr(nxt, "name", None) == "br" or not str(nxt).strip()):
            run.append(nxt)
            nxt = nxt.next_sibling
        if sum(1 for x in run if getattr(x, "name", None) == "br") < 2:
            continue
        first = new_tag("p")
        for x in list(p.children):
            if x is br:
                break
            first.append(x.extract())
        if text_of(first) or first.find("img"):
            p.insert_before(first)
        for x in run:
            x.extract()


def bold_lines_to_headings(root: Tag) -> None:
    """In a Markdown digest, a short line all in bold is the title of an item."""
    for p in root.find_all("p"):
        strong = p.find("strong")
        if strong and text_of(strong) == text_of(p) and len(text_of(p)) < 110:
            strong.unwrap()
            p.name = "h2"


def toc_entries(title: str, headings: list[tuple[str, str, str]]) -> list[tuple[str, str]]:
    """Opening first, then articles; sections only when the issue has no separate articles."""
    for level in ("h1", "h2", "h3"):
        found = [(hid, text) for name, hid, text in headings if name == level]
        if len(found) >= 2:
            return [("start", title)] + found[:60]
    return [("start", title)]


def build_nav(title: str, lang: str, entries: list[tuple[str, str]]) -> str:
    items = "\n".join(
        f'<li><a href="text/content.xhtml#{xml_escape(hid)}">{xml_escape(text)}</a></li>' for hid, text in entries
    )
    body = (
        f'<nav epub:type="toc" id="toc">\n<h1>{xml_escape(title)}</h1>\n<ol>\n{items}\n</ol>\n</nav>\n'
        '<nav epub:type="landmarks" hidden="hidden">\n<ol>\n'
        '<li><a epub:type="bodymatter" href="text/content.xhtml#start">Start</a></li>\n'
        "</ol>\n</nav>\n"
    )
    return xhtml_page(title, lang, body, css_href="styles/stylesheet.css")


def build_ncx(uid: str, title: str, author: str, entries: list[tuple[str, str]]) -> str:
    navpoints = [
        ncx_point(f"np-{i}", i, text, f"text/content.xhtml#{hid}")
        for i, (hid, text) in enumerate(entries, 1)
    ]
    author_meta = f"    <meta name=\"dc:creator\" content=\"{xml_escape(author)}\"/>\n" if author else ""
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<ncx xmlns=\"http://www.daisy.org/z3986/2005/ncx/\" version=\"2005-1\">\n"
        "  <head>\n"
        f"    <meta name=\"dtb:uid\" content=\"{xml_escape(uid)}\"/>\n"
        "    <meta name=\"dtb:depth\" content=\"1\"/>\n"
        "    <meta name=\"dtb:totalPageCount\" content=\"0\"/>\n"
        "    <meta name=\"dtb:maxPageNumber\" content=\"0\"/>\n"
        f"{author_meta}"
        "  </head>\n"
        f"  <docTitle><text>{xml_escape(title)}</text></docTitle>\n"
        "  <navMap>\n"
        + "\n".join(navpoints)
        + "\n  </navMap>\n</ncx>\n"
    )


def ncx_point(pid: str, play: int, label: str, href: str) -> str:
    return (
        f'    <navPoint id="{pid}" playOrder="{play}">\n'
        f"      <navLabel><text>{xml_escape(label)}</text></navLabel>\n"
        f'      <content src="{xml_escape(href)}"/>\n'
        "    </navPoint>"
    )


def media_type(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".css": "text/css",
        ".xhtml": "application/xhtml+xml",
        ".ncx": "application/x-dtbncx+xml",
    }.get(ext, "application/octet-stream")


def build_opf(uid: str, title: str, author: str, lang: str, issue_date: str,
              source_url: str, image_names: list[str], has_cover: bool) -> str:
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    metas = [
        f'    <dc:identifier id="uid">{xml_escape(uid)}</dc:identifier>',
        f"    <dc:title>{xml_escape(title)}</dc:title>",
        f"    <dc:language>{xml_escape(lang)}</dc:language>",
        f'    <meta property="dcterms:modified">{modified}</meta>',
        f"    <dc:date>{xml_escape(issue_date)}</dc:date>",
    ]
    if author:
        metas.append(f"    <dc:creator>{xml_escape(author)}</dc:creator>")
    if source_url:
        metas.append(f"    <dc:source>{xml_escape(source_url)}</dc:source>")
    if has_cover:
        metas.append('    <meta name="cover" content="cover-image"/>')
    items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '    <item id="css" href="styles/stylesheet.css" media-type="text/css"/>',
        '    <item id="content" href="text/content.xhtml" media-type="application/xhtml+xml"/>',
    ]
    if has_cover:
        items.append('    <item id="cover-image" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>')
    for i, name in enumerate(image_names):
        items.append(
            f'    <item id="img-{i:03d}" href="images/{xml_escape(name)}" media-type="{media_type(Path(name))}"/>'
        )
    spine = [
        '    <itemref idref="content"/>',
    ]
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<package xmlns=\"http://www.idpf.org/2007/opf\" version=\"3.0\" unique-identifier=\"uid\" xml:lang=\""
        + xml_escape(lang) + "\">\n"
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        + "\n".join(metas) + "\n"
        "  </metadata>\n"
        "  <manifest>\n" + "\n".join(items) + "\n  </manifest>\n"
        '  <spine toc="ncx">\n' + "\n".join(spine) + "\n  </spine>\n"
        "</package>\n"
    )


def write_epub(out: Path, files: dict[str, bytes | str]) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w") as zf:
        # mimetype must be first and stored uncompressed
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            if name == "mimetype":
                continue
            payload = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, payload, compress_type=zipfile.ZIP_DEFLATED)


def validate_epub(path: Path) -> None:
    proc = subprocess.run(["unzip", "-t", str(path)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"unzip -t failed:\n{proc.stdout}\n{proc.stderr}")
    log("unzip -t: OK")
    epubcheck = shutil_which("epubcheck")
    if epubcheck:
        proc = subprocess.run([epubcheck, str(path)], capture_output=True, text=True)
        log(proc.stdout or "")
        if proc.stderr:
            log(proc.stderr)
        if proc.returncode != 0:
            log("epubcheck reported issues (continuing if only warnings).")
        else:
            log("epubcheck: OK")
    else:
        log("epubcheck not installed; skipped.")


def shutil_which(name: str) -> str | None:
    import shutil
    return shutil.which(name)


def render_preview(content_xhtml: str, images_dir: Path | None, dest_dir: Path, stem: str) -> list[Path]:
    """Render the first pages to PNG via weasyprint + pdftoppm (layout check, not a Kindle emulator)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    def body_of(xhtml: str) -> str:
        m = re.search(r"<body[^>]*>(.*)</body>", xhtml, re.S | re.I)
        return m.group(1) if m else xhtml

    body = body_of(content_xhtml)
    if images_dir:
        # paths in xhtml are ../images/foo.jpg relative to text/; in preview html they should be file URIs
        def repl(m):
            name = m.group(1)
            p = (images_dir / name).resolve()
            return f'src="{p.as_uri()}"'
        body = re.sub(r'src="\.\./images/([^"]+)"', repl, body)
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
        f"<style>{STYLESHEET}\n{PREVIEW_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )
    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        html_path = tdir / "preview.html"
        pdf_path = tdir / "preview.pdf"
        html_path.write_text(html, encoding="utf-8")
        from weasyprint import HTML
        HTML(filename=str(html_path)).write_pdf(str(pdf_path))
        prefix = tdir / "page"
        subprocess.run(
            ["pdftoppm", "-png", "-r", "140", "-f", "1", "-l", "8", str(pdf_path), str(prefix)],
            check=True,
        )
        written: list[Path] = []
        for i, src in enumerate(sorted(tdir.glob("page-*.png")), 1):
            dest = dest_dir / f"{stem}-p{i}.png"
            dest.write_bytes(src.read_bytes())
            written.append(dest)
            log(f"preview: {dest}")
        return written


def build(args: argparse.Namespace) -> Path:
    if args.from_markdown:
        source_html = markdown_to_html(Path(args.from_markdown))
        already_clean = True
    else:
        source_html = read_text(Path(args.html))
        already_clean = bool(args.already_clean)

    newsletter = (args.newsletter or "").strip()
    title = (args.title or "").strip() or newsletter or "Untitled"
    entry = newsletter_entry(newsletter)
    author = entry["author"] if "author" in entry else (args.author or "").strip()
    newsletter = entry.get("name", newsletter)
    if entry.get("title_prefix"):
        short = re.sub(rf"^\s*{entry['title_prefix']}", "", title, flags=re.I).strip()
        title = short[:1].upper() + short[1:] if short else title
    if author.lower() == newsletter.lower():
        author = ""
    settings = load_json(HERE / "config.local.json")
    ui = UI_TEXT.get(args.ui_lang or settings.get("ui_lang", "en"), UI_TEXT["en"])
    issue_date = iso_date(args.date)
    url = (args.url or "").strip()
    lang_override = (args.lang or "").strip()

    out = Path(args.out).resolve()
    with tempfile.TemporaryDirectory(prefix="epubbuild-") as td:
        workdir = Path(td)
        root, images = extract_and_clean(source_html, already_clean, url or None, workdir)
        text = text_of(root)
        if len(text) < 80 and not root.find("img"):
            raise SystemExit("Extracted content is almost empty; check the HTML source.")
        lang = lang_override or detect_language(text)
        body_html = inner_xhtml(root)
        # Avoid repeating a first h1 that is just the title/newsletter line
        body_soup = BeautifulSoup(f"<div id='x'>{body_html}</div>", "lxml")
        x = body_soup.find(id="x")
        firsts = [c for c in (list(x.children) if x else []) if isinstance(c, Tag)]
        if firsts and firsts[0].name in {"h1", "h2", "p"} and _similar(text_of(firsts[0]), title, newsletter):
            firsts[0].decompose()
            firsts = firsts[1:]
        # short brand masthead + "the latest from..." tagline
        if firsts and firsts[0].name in {"h1", "h2"} and len(text_of(firsts[0])) < 60:
            nxt = firsts[1] if len(firsts) > 1 else None
            tag = text_of(nxt) if nxt is not None else ""
            if nxt is not None and nxt.name == "p" and tag.lower().startswith("the latest from"):
                firsts[0].decompose()
                nxt.decompose()
        if x is not None:
            for el in list(x.find_all(["p", "a", "span", "strong", "em"])):
                if el.decomposed or el.parent is None:
                    continue
                if not text_of(el) and not el.find("img"):
                    el.decompose()  # empty leftovers (e.g. emptied logo links)
        if args.from_markdown:
            bold_lines_to_headings(x)
        polish(x)
        # A short h3 right at the start is the subtitle
        deck = ""
        first = x.find(True)
        if first is not None and first.name == "h3" and len(text_of(first)) < 200:
            deck = text_of(first)
            first.decompose()
        headings = heading_ids(x)
        h1s = [h for h in x.find_all("h1") if h.get("id")]
        articles = [(h["id"], text_of(h)) for h in h1s] if len(h1s) >= 2 else []
        for h in h1s if articles else []:
            h["class"] = "article"
        body_html = inner_xhtml(x)

        details = f"{short_date(issue_date, ui)}  ·  {reading_minutes(text_of(x))} {ui['minutes']}"
        meta = "  ·  ".join(v for v in (author, details) if v)
        body_html = opening_html(newsletter, title, deck, meta, articles, ui) + "\n" + body_html
        if url:
            body_html += f'\n<p class="read-online"><a href="{xml_escape(url)}">{ui["online"]}</a></p>'
        entries = toc_entries(title, headings)
        # The Kindle library shows this under the title
        byline = " · ".join(v for v in (author, newsletter) if v)

        content_x = xhtml_page(title, lang, body_html)
        uid = f"urn:uuid:{uuid.uuid4()}"
        cover_path = workdir / "images" / "cover.jpg"
        (workdir / "images").mkdir(parents=True, exist_ok=True)
        draw_cover(cover_path, newsletter, title, author, details)

        image_files = []
        files: dict[str, bytes | str] = {
            "META-INF/container.xml": CONTAINER_XML,
            "EPUB/styles/stylesheet.css": STYLESHEET,
            "EPUB/text/content.xhtml": content_x,
            "EPUB/nav.xhtml": build_nav(title, lang, entries),
            "EPUB/toc.ncx": build_ncx(uid, title, byline, entries),
            "EPUB/images/cover.jpg": cover_path.read_bytes(),
        }
        for p in images:
            if f"images/{p.name}" not in body_html:
                continue  # dropped with chrome; don't ship unreferenced images
            files[f"EPUB/images/{p.name}"] = p.read_bytes()
            image_files.append(p.name)
        files["EPUB/content.opf"] = build_opf(
            uid, title, byline, lang, issue_date, url, image_files, has_cover=True
        )
        write_epub(out, files)
        validate_epub(out)
        if args.preview:
            render_preview(content_x, workdir / "images", Path(args.preview), Path(args.preview_stem or out.stem))
        log(f"Wrote {out} ({out.stat().st_size} bytes), lang={lang}, images={len(image_files)}")
        return out


def _similar(text: str, title: str, newsletter: str) -> bool:
    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", (s or "").lower())
    t = norm(text)
    if not t:
        return False
    if t == norm(title) or t == norm(newsletter):
        return True
    if title and (t in norm(title) or norm(title) in t) and abs(len(t) - len(norm(title))) < 20:
        return True
    return False


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Build a clean EPUB3 for Kindle from newsletter HTML or Markdown.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--html", help="Path to the email/issue HTML")
    src.add_argument("--from-markdown", help="Path to a Markdown file (e.g. AI Digest)")
    p.add_argument("--title", required=True, help="Issue title (also used as EPUB / email subject)")
    p.add_argument("--newsletter", default="", help="Publication name, e.g. The Marginalian")
    p.add_argument("--author", default="", help="Author; newsletters.json wins when it has an entry")
    p.add_argument("--date", default="", help="Issue date (YYYY-MM-DD or '22 November 2026')")
    p.add_argument("--url", default="", help="Canonical 'read online' URL")
    p.add_argument("--lang", default="", help="Override language (BCP-47). Detected per issue if omitted.")
    p.add_argument("--ui-lang", default="", choices=["", *UI_TEXT], help="Language of the cover date and labels")
    p.add_argument("--out", required=True, help="Output .epub path")
    p.add_argument("--already-clean", action="store_true",
                   help="Skip email-chrome extraction (for already editorial HTML)")
    p.add_argument("--preview", default="", help="Directory to write the first page PNGs")
    p.add_argument("--preview-stem", default="", help="Filename stem for preview PNGs")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    build(args)


if __name__ == "__main__":
    main()
