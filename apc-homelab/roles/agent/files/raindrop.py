#!/usr/bin/env python3
"""Turns Raindrop bookmarks that n8n saved into clippings. Run by `brain-run raindrop`.

n8n lists the bookmarks of one Raindrop collection and saves each one to the inbox folder as
`raindrop-<id>.json` (the bookmark's fields, as JSON). For every file this job:

* skips the bookmark only when this job already imported it (the id is in the state file) or a
  clipping with that `raindrop_id` is already in Input/Clippings or waiting in the inbox. A bookmark
  that has an older note somewhere else in the vault is still imported;
* fetches the web page and keeps its readable text (articles and documents; not videos or podcasts);
* writes a clipping `.md` to the inbox in the vault's clipping format with an empty `summary:`, with
  your own Raindrop note and highlights first, then the excerpt and the site text. The `process`
  job then moves it into Input/Clippings and has Claude write the summary and link related notes.

At most `--limit` bookmarks are handled per run, newest first, so a big collection arrives over
several runs without overloading the summary step: the rest stay as files for the next run.
Pages are fetched with a strict guard (public addresses only, checked again at every redirect, size
and time limits). Claude is not involved here, and the vault is only read.
Exit codes: 0 done, 2 bad arguments.
"""
import argparse
import datetime
import html.parser
import ipaddress
import json
import os
import re
import socket
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import newsletters  # noqa: E402  (same folder; reuses the safe clipping file name)
import sitecleanup  # noqa: E402  (same folder; tidies a page's text)

FILE = re.compile(r"^raindrop-(\d{1,20})\.json$")
ID_LINE = re.compile(r"^raindrop_id:[ \t]*(\d+)[ \t]*$", re.M)
PER_RUN = 5
MAX_TRIES = 3            # fetch attempts for a page that fails in a way that may pass later
STATE_KEEP = 5000        # ids remembered in the state file
HEAD_BYTES = 4096        # how much of each note is searched for raindrop_id
CURLY_SINGLE = {ord(c): "'" for c in "\u2018\u2019\u201b\u02bc"}   # ‘ ’ ‛ ʼ
SOURCE_TAG = "sourceℹ/raindrop"
LIMITS = {"title": 300, "excerpt": 2000, "note": 5000, "text": 3000, "link": 2000}
MAX_TAGS, MAX_HIGHLIGHTS = 20, 50
VIDEO_HOSTS = ("youtube.com", "youtu.be", "vimeo.com")
PODCAST_HOSTS = ("podcasts.apple.com", "open.spotify.com", "overcast.fm", "pca.st")
MAX_PAGE_BYTES = 3_000_000
MAX_SITE_TEXT = 30000
FETCH_TIMEOUT = 20
MAX_REDIRECTS = 5
USER_AGENT = "Mozilla/5.0 (compatible; homelab-raindrop/1.0)"


def log(message):
    print("raindrop: " + message, file=sys.stderr)


# ---------------------------------------------------------------- what is already imported

def note_ids(folder):
    """The raindrop_id of every .md note directly in a folder (read from the first few KB)."""
    found = set()
    for path in Path(folder).glob("*.md"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                found.update(ID_LINE.findall(fh.read(HEAD_BYTES)))
        except OSError:
            continue
    return found


def load_state(path):
    """{"ids": [...], "tries": {id: n}}"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        ids = [str(i) for i in data.get("ids", []) if re.fullmatch(r"\d{1,20}", str(i))]
        tries = {str(k): int(v) for k, v in (data.get("tries") or {}).items() if re.fullmatch(r"\d{1,20}", str(k))}
        return {"ids": ids, "tries": tries}
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError, TypeError):
        log("state file unreadable, starting it again: %s" % path)
    return {"ids": [], "tries": {}}


def save_state(path, state):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".raindrop-state-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"ids": state["ids"][-STATE_KEEP:], "tries": state["tries"]}, fh)
    os.replace(tmp, path)


# ---------------------------------------------------------------- one bookmark

def straighten(text):
    """Curly single quotes and apostrophes become a plain ' (they render oddly in some Obsidian themes)."""
    return str(text or "").translate(CURLY_SINGLE)


def one_line(value, limit):
    return re.sub(r"\s+", " ", straighten(value)).strip()[:limit]


def parse_item(text, file_id):
    """A cleaned bookmark dict, or None when the file is not a usable bookmark."""
    try:
        raw = json.loads(text)
    except ValueError:
        return None
    if not isinstance(raw, dict) or str(raw.get("id", "")) != file_id:
        return None
    link = one_line(raw.get("link"), LIMITS["link"])
    if not re.match(r"^https?://[^\s@]+$", link):
        return None
    tags = []
    for tag in raw.get("tags") or []:
        tag = re.sub(r"[^\w/ℹ-]", "", re.sub(r"\s+", "-", str(tag).strip().lstrip("#")))[:60]
        if tag and not tag.isdigit() and tag not in tags:
            tags.append(tag)
    highlights = []
    for h in (raw.get("highlights") or [])[:MAX_HIGHLIGHTS]:
        if isinstance(h, dict) and str(h.get("text") or "").strip():
            highlights.append({"text": straighten(h["text"]).strip()[:LIMITS["text"]],
                               "note": straighten(h.get("note")).strip()[:LIMITS["text"]]})
    return {
        "id": file_id,
        "title": one_line(raw.get("title"), LIMITS["title"]) or link,
        "link": link,
        "type": one_line(raw.get("type"), 20).lower(),
        "excerpt": straighten(raw.get("excerpt")).strip()[:LIMITS["excerpt"]],
        "note": straighten(raw.get("note")).strip()[:LIMITS["note"]],
        "tags": tags[:MAX_TAGS],
        "created": one_line(raw.get("created"), 40),
        "last_update": one_line(raw.get("lastUpdate"), 40),
        "highlights": highlights,
    }


def date_of(stamp, fallback):
    m = re.match(r"^\d{4}-\d{2}-\d{2}", stamp or "")
    return m.group(0) if m else fallback


def medium(item):
    host = re.sub(r"^https?://(www\.|m\.)?", "", item["link"]).split("/")[0].split(":")[0].lower()
    if item["type"] == "video" or any(host == h or host.endswith("." + h) for h in VIDEO_HOSTS):
        return "video"
    if any(host == h or host.endswith("." + h) for h in PODCAST_HOSTS):
        return "podcast"
    return {"image": "image", "document": "document", "audio": "audio"}.get(item["type"], "article")


# ---------------------------------------------------------------- the web page

class Refused(Exception):
    """The address is not public, or the scheme is not http(s). Never retried."""


def check_url(url, resolver=socket.getaddrinfo):
    """Raises Refused unless the URL is http(s) and every address its host resolves to is public."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise Refused("not a plain http(s) address")
    try:
        infos = resolver(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise ConnectionError("name not found: %s" % exc)
    if not infos:
        raise ConnectionError("name not found")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise Refused("that address points at a private network")


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def __init__(self, check):
        self.check = check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.check(urllib.parse.urljoin(req.full_url, newurl))   # raises before anything is requested
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_page(url, check=check_url, timeout=FETCH_TIMEOUT):
    """The page's HTML text. Raises Refused (never retry), ConnectionError (may pass later)."""
    check(url)
    opener = urllib.request.build_opener(_GuardedRedirects(check))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,text/plain;q=0.5"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            kind = resp.headers.get_content_type()
            if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
                raise Refused("not a web page (%s)" % kind)
            data = resp.read(MAX_PAGE_BYTES + 1)
            charset = resp.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as exc:
        if exc.code in (408, 425, 429) or exc.code >= 500:
            raise ConnectionError("the site answered %d" % exc.code)
        raise Refused("the site answered %d" % exc.code)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, Refused):
            raise reason
        raise ConnectionError(str(reason)[:100])
    if len(data) > MAX_PAGE_BYTES:
        data = data[:MAX_PAGE_BYTES]
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


class _Text(html.parser.HTMLParser):
    """Readable text of one part of a page. scope is "article", "main" or "body"."""
    SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "head", "form", "nav", "footer", "aside", "button", "select"}
    BLOCK = {"p", "div", "section", "article", "main", "li", "ul", "ol", "br", "tr", "table", "blockquote", "pre", "figure", "figcaption", "dd", "dt", "header"}
    HEAD = {"h1": "## ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "#### ", "h6": "#### "}

    def __init__(self, scope):
        super().__init__(convert_charrefs=True)
        self.scope, self.skip, self.inside = scope, 0, 0
        self.parts = []

    def active(self):
        return self.scope == "body" or self.inside > 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if tag == self.scope:
            self.inside += 1
        if self.skip or not self.active():
            return
        if tag in self.HEAD:
            self.parts.append("\n\n" + self.HEAD[tag])
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag == self.scope:
            self.inside = max(0, self.inside - 1)
        if not self.skip and self.active() and (tag in self.BLOCK or tag in self.HEAD):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip and self.active():
            self.parts.append(data)


def drop_link_lists(lines, run=8, short=40):
    """Removes runs of `run` or more very short list items in a row: menus, language lists, tag
    clouds. Ordinary bullet lists have longer items or fewer of them."""
    out, i = [], 0
    while i < len(lines):
        j = i
        while j < len(lines) and lines[j].startswith("- ") and len(lines[j]) <= short:
            j += 1
        if j - i >= run:
            i = j
        else:
            out.append(lines[i])
            i += 1
    return out


def site_text(page):
    """The readable text of a page: the <article>, else <main>, else the whole body."""
    best = ""
    for scope in ("article", "main", "body"):
        parser = _Text(scope)
        try:
            parser.feed(page)
            parser.close()
        except Exception:   # a broken page is not worth a failed run
            continue
        lines, last = [], None
        for raw in straighten("".join(parser.parts)).splitlines():  # after the parser: &rsquo; is decoded by now
            line = re.sub(r"[ \t ]+", " ", raw).strip()
            if re.match(r"^summary:\s*(\"\")?\s*$", line, re.I):
                line += " ."          # `process` looks for an empty `summary:` line
            if line and line != last:
                lines.append(line)
            last = line
        lines = drop_link_lists(sitecleanup.clean(lines))
        text = re.sub(r"\n{3,}", "\n\n", "\n\n".join(lines)).strip()
        if len(text) >= 500:
            return text[:MAX_SITE_TEXT]
        if len(text) > len(best):
            best = text
    return best[:MAX_SITE_TEXT]


# ---------------------------------------------------------------- the clipping

def quote(text):
    return "\n".join("> " + line if line.strip() else ">" for line in text.splitlines())


def build_note(item, today, text="", why=""):
    q = lambda s: json.dumps(s, ensure_ascii=False)  # a double-quoted YAML string
    desc = one_line(item["excerpt"] or text, 200)
    lines = ["---", "title: %s" % q(item["title"]), "source: %s" % q(item["link"]), "author:", "published:",
             "created: %s" % date_of(item["created"], today), "description: %s" % q(desc), "summary:",
             "medium: %s" % medium(item), "tags:"]
    lines += ["  - %s" % t for t in [SOURCE_TAG] + item["tags"]]
    lines += ["raindrop_id: %s" % item["id"]]
    if item["last_update"]:
        lines += ["raindrop_last_update: %s" % item["last_update"]]
    lines += ["---", "", "# [%s](%s)" % (re.sub(r"[\[\]]", "", item["title"]), item["link"]), ""]
    if item["note"]:
        lines += ["## My note", item["note"], ""]
    if item["highlights"]:
        lines += ["## My highlights", ""]
        for h in item["highlights"]:
            lines += [quote(h["text"])]
            if h["note"]:
                lines += [">", quote("**Note:** " + h["note"])]
            lines += [""]
    if item["excerpt"]:
        lines += ["## Excerpt", item["excerpt"], ""]
    if text:
        lines += ["## Site text", "", text, ""]
    elif why:
        lines += ["> Site text not saved: %s." % why, ""]
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------- main

def main(argv=None, fetch=None):
    parser = argparse.ArgumentParser(description="Turn saved Raindrop bookmarks into clippings.")
    parser.add_argument("--inbox", required=True, help="the inbox folder n8n writes raindrop-<id>.json into")
    parser.add_argument("--vault", required=True, help="the vault folder (Input/Clippings is read to find bookmarks already imported)")
    parser.add_argument("--state", required=True, help="a small file remembering imported ids, outside the vault")
    parser.add_argument("--limit", type=int, default=PER_RUN, help="most bookmarks to handle in one run")
    args = parser.parse_args(argv)
    fetch = fetch or fetch_page

    inbox, vault = Path(args.inbox), Path(args.vault)
    if args.limit < 1:
        log("--limit must be at least 1")
        return 2
    if not inbox.is_dir() or not vault.is_dir():
        log("not a folder: %s" % (inbox if not inbox.is_dir() else vault))
        return 2
    os.umask(0o002)

    files = sorted(f for f in inbox.glob("raindrop-*.json") if FILE.match(f.name) and f.is_file() and not f.is_symlink())
    if not files:
        print("no bookmarks waiting")
        return 0

    state = load_state(args.state)
    known = set(state["ids"]) | note_ids(vault / "Input" / "Clippings") | note_ids(inbox)
    fresh, skipped = [], 0
    for f in files:
        file_id = FILE.match(f.name).group(1)
        item = parse_item(f.read_text(encoding="utf-8", errors="replace"), file_id)
        try:
            if item is None:
                log("%s: not a usable bookmark, removed" % f.name)
                f.unlink()
            elif item["id"] in known:
                skipped += 1
                f.unlink()
            else:
                fresh.append((item, f))
        except OSError as exc:
            log("%s: could not be removed: %s" % (f.name, exc))

    fresh.sort(key=lambda pair: pair[0]["created"], reverse=True)   # newest first
    today = datetime.date.today().isoformat()
    imported = retry = 0
    try:
        for item, f in fresh[:args.limit]:
            text, why = "", ""
            if medium(item) in ("article", "document"):
                try:
                    text = site_text(fetch(item["link"]))
                    why = "" if text else "the page has no readable text"
                except Refused as exc:
                    why = str(exc)
                except ConnectionError as exc:
                    tries = state["tries"].get(item["id"], 0) + 1
                    state["tries"][item["id"]] = tries
                    if tries < MAX_TRIES:
                        log("%s: %s (try %d of %d, kept for the next run)" % (f.name, exc, tries, MAX_TRIES))
                        retry += 1
                        continue
                    why = "the page could not be fetched: %s" % exc
            name = newsletters.clipping_name(item["title"], inbox)
            with open(inbox / name, "x", encoding="utf-8") as fh:
                fh.write(build_note(item, today, text, why))
            state["ids"].append(item["id"])
            state["tries"].pop(item["id"], None)
            imported += 1
            print("%s -> %s%s" % (f.name, name, " (%s)" % why if why else ""))
            try:
                f.unlink()
            except OSError as exc:
                log("%s: imported, but could not be removed: %s" % (f.name, exc))
    finally:
        save_state(args.state, state)
    waiting = len(fresh) - imported
    print("imported %d, already had %d%s" % (imported, skipped, (", %d more for the next run" % waiting) if waiting else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
