"""Read pins from the user's own Pinterest data.

Two inputs, one output shape:

* The Pinterest data export (Settings → Privacy and data → Request your
  data), a .zip or an unpacked folder. Pinterest does not document the file
  layout and it has changed over time, so this parser is deliberately
  tolerant: it looks for pin-like records in JSON, CSV, HTML and text files
  instead of relying on fixed file names. Run `lifeos taste inspect` on a
  real export before importing and adjust here if something is missed.
* A list of pins captured in a browser pass (JSON list of dicts).

Every pin comes out as:
  {external_id, title, description, board, section, link, image_url, secret}

Nothing is fetched here and no images are downloaded.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
import zipfile
from pathlib import Path

IMAGE_HOST = re.compile(r"https?://i\.pinimg\.com/[^\s\"'<>)]+", re.I)
PIN_URL = re.compile(r"pinterest\.[a-z.]+/pin/(\d+)", re.I)

# Normalised key → canonical field. Keys are lower-cased with non-letters removed.
FIELD_KEYS = {
    "id": "external_id", "pinid": "external_id",
    "title": "title", "name": "title", "gridtitle": "title",
    "description": "description", "details": "description", "note": "description",
    "board": "board", "boardname": "board", "boardtitle": "board",
    "section": "section", "sectionname": "section", "boardsection": "section",
    "link": "link", "url": "link", "sourceurl": "link", "originallink": "link", "destinationlink": "link",
    "image": "image_url", "imageurl": "image_url", "imagelargeurl": "image_url",
    "imageoriginalurl": "image_url", "media": "image_url", "mediaurl": "image_url",
    "privacy": "privacy", "secret": "secret", "boardprivacy": "privacy",
}
SECRET_WORDS = ("secret", "protected", "private")
PIN_FIELDS = ("external_id", "title", "description", "board", "section", "link", "image_url")


def _norm_key(k: str) -> str:
    return re.sub(r"[^a-z]", "", str(k).lower())


def _first_image(v) -> str | None:
    """Image fields come as a string, a dict of sizes, or a list."""
    if isinstance(v, str):
        m = IMAGE_HOST.search(v)
        return m.group(0) if m else (v if v.startswith("http") else None)
    if isinstance(v, dict):
        # prefer the largest named size, then any url inside
        for size in ("originals", "orig", "1200x", "736x", "600x", "474x", "236x"):
            if size in v:
                got = _first_image(v[size])
                if got:
                    return got
        for key in ("url", "src"):
            if isinstance(v.get(key), str):
                return v[key]
        for x in v.values():
            got = _first_image(x)
            if got:
                return got
    if isinstance(v, list):
        for x in v:
            got = _first_image(x)
            if got:
                return got
    return None


def _record(raw: dict, board_names: dict | None = None) -> dict | None:
    """Map one raw dict onto the pin shape. Returns None if it is not a pin."""
    pin: dict = {}
    for k, v in raw.items():
        field = FIELD_KEYS.get(_norm_key(k))
        if not field or v in (None, "", [], {}):
            continue
        if field == "image_url":
            v = _first_image(v)
        elif field == "board" and isinstance(v, dict):
            bid = str(v.get("id", ""))
            known = (board_names or {}).get(bid)
            if known and known[1]:
                pin["secret"] = True
            if str(v.get("privacy", "")).lower() in SECRET_WORDS:
                pin["secret"] = True
            v = v.get("name") or (known[0] if known else None)
        elif field == "section" and isinstance(v, dict):
            v = v.get("title") or v.get("name")
        elif isinstance(v, (dict, list)):
            continue
        if v not in (None, ""):
            pin.setdefault(field, v if field in ("secret",) else str(v).strip())
    bid = str(raw.get("board_id") or raw.get("boardId") or "")
    if board_names and bid in board_names:
        pin.setdefault("board", board_names[bid][0])
        if board_names[bid][1]:
            pin["secret"] = True
    if not pin.get("image_url"):
        # an image URL anywhere in the record still counts
        pin["image_url"] = _first_image(json.dumps(raw, ensure_ascii=False))
    link = pin.get("link") or ""
    m = PIN_URL.search(link)
    if m and not pin.get("external_id"):
        pin["external_id"] = m.group(1)
    if not pin.get("image_url") and not m:
        return None  # nothing to look at and nothing to point to: not a pin
    return _finish(pin)


def _finish(pin: dict) -> dict:
    privacy = str(pin.pop("privacy", "")).lower()
    secret = pin.get("secret")
    pin["secret"] = bool(secret in (True, "true", "True", "1", 1) or privacy in SECRET_WORDS)
    if not pin.get("external_id"):
        basis = pin.get("image_url") or pin.get("link") or json.dumps(pin, sort_keys=True)
        pin["external_id"] = "img_" + hashlib.sha1(basis.encode()).hexdigest()[:16]
    for f in PIN_FIELDS:
        pin.setdefault(f, None)
    return pin


# -- file readers ---------------------------------------------------------------------
def _walk_json(node, out: list, boards: dict, board_ctx: str | None = None):
    if isinstance(node, list):
        for x in node:
            _walk_json(x, out, boards, board_ctx)
        return
    if not isinstance(node, dict):
        return
    keys = {_norm_key(k) for k in node}
    nested_pins = next((node[k] for k in node if _norm_key(k) in ("pins", "items")
                        and isinstance(node[k], list)), None)
    if nested_pins is not None:
        # a board (or section) object holding its pins
        name = node.get("name") or node.get("title") or board_ctx
        secret = str(node.get("privacy", "")).lower() in SECRET_WORDS
        if node.get("id") is not None and name:
            boards[str(node["id"])] = (name, secret)
        for p in nested_pins:
            if isinstance(p, dict):
                p = {**p}
                p.setdefault("board", name)
                if secret:
                    p["secret"] = True
            _walk_json(p, out, boards, name)
        return
    if keys & {"pincount", "followercount", "collaboratorcount"}:
        # a board description (its cover image is not a pin)
        if node.get("id") is not None and (node.get("name") or node.get("title")):
            boards[str(node["id"])] = (node.get("name") or node.get("title"),
                                       str(node.get("privacy", "")).lower() in SECRET_WORDS)
        return
    rec = _record(node, boards) if (keys & set(FIELD_KEYS)) else None
    if rec:
        if not rec["board"] and board_ctx:
            rec["board"] = board_ctx
        out.append(rec)
        return
    for v in node.values():
        if isinstance(v, (dict, list)):
            _walk_json(v, out, boards, board_ctx)


KV_LINE = re.compile(r"^\s*([A-Za-z][A-Za-z _]{1,30}):\s*(.+?)\s*$")


RECORD_SEP = "\x1e"


def _kv_blocks(text: str, blank_line_splits: bool = True) -> list[dict]:
    """'Key: value' records. A record ends at a repeated key, a record
    separator (<hr> in HTML), or - in plain text - a blank line."""
    blocks, cur = [], {}
    for line in text.splitlines():
        m = KV_LINE.match(line)
        if m and _norm_key(m.group(1)) in FIELD_KEYS:
            k = m.group(1)
            if k in cur:  # a repeated key starts a new record
                blocks.append(cur)
                cur = {}
            cur[k] = m.group(2)
        elif cur and (line.strip() == RECORD_SEP or (blank_line_splits and not line.strip())):
            blocks.append(cur)
            cur = {}
    if cur:
        blocks.append(cur)
    return blocks


def _html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    # keep image and link targets visible as text so the record parser sees them
    raw = re.sub(r'(?is)<img[^>]+src="([^"]+)"[^>]*>', r"\nImage: \1\n", raw)
    raw = re.sub(r'(?is)<a[^>]+href="([^"]+)"[^>]*>', r"\nLink: \1\n", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|h\d|section|td|th|span)>", "\n", raw)
    raw = re.sub(r"(?i)<hr[^>]*>|</(article|tr|li)>", "\n" + RECORD_SEP + "\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", "", raw))


def _read_member(name: str, data: bytes, out: list, boards: dict):
    low = name.lower()
    text = data.decode("utf-8", errors="replace")
    if low.endswith(".json"):
        try:
            _walk_json(json.loads(text), out, boards)
        except json.JSONDecodeError:
            pass
    elif low.endswith(".csv"):
        for row in csv.DictReader(io.StringIO(text)):
            rec = _record(row, boards)
            if rec:
                out.append(rec)
    elif low.endswith((".html", ".htm", ".txt")):
        is_html = low.endswith((".html", ".htm"))
        if is_html:
            text = _html_to_text(text)
        for block in _kv_blocks(text, blank_line_splits=not is_html):
            rec = _record(block, boards)
            if rec:
                out.append(rec)


def read_export(path: str | Path) -> list[dict]:
    """Pins from a Pinterest export (.zip, folder, or a single file)."""
    path = Path(path).expanduser()
    out: list[dict] = []
    boards: dict[str, tuple[str, bool]] = {}
    members: list[tuple[str, bytes]] = []
    if path.is_dir():
        members = [(str(p.relative_to(path)), p.read_bytes()) for p in sorted(path.rglob("*")) if p.is_file()]
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            members = [(n, z.read(n)) for n in sorted(z.namelist()) if not n.endswith("/")]
    else:
        members = [(path.name, path.read_bytes())]
    # boards files first so pins can resolve board ids to names
    members.sort(key=lambda m: (0 if "board" in m[0].lower() else 1, m[0]))
    for name, data in members:
        _read_member(name, data, out, boards)
    return dedupe(out)


def from_items(items: list[dict]) -> list[dict]:
    """Pins captured some other way (browser pass); same normalisation."""
    out = []
    for raw in items:
        rec = _record(raw)
        if rec:
            out.append(rec)
    return dedupe(out)


def dedupe(pins: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for p in pins:
        cur = seen.get(p["external_id"])
        if cur is None:
            seen[p["external_id"]] = p
        else:  # merge: keep whichever fields are filled
            for k, v in p.items():
                if not cur.get(k) and v:
                    cur[k] = v
    return list(seen.values())


def board_counts(pins: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in pins:
        out[p.get("board") or "(no board)"] = out.get(p.get("board") or "(no board)", 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))
