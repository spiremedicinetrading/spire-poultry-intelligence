#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SPIRE Poultry Intelligence — hourly market-prices updater (V12, market prices).
Fetches the live Egyptian poultry-market pages, parses their price tables,
and writes prices.json (repo root) for the app's "أسعار السوق اليوم" screen.

Sources (both verified live 2026-12-07, server-rendered HTML tables):
  1. دواجن توداي (PRIMARY)  https://www.dwajntoday.com/price-today
     One page, 68 items, updated several times a day. Tables carry
     class "ledger" with data-l cell labels, a <span class="chg up|down|same">
     change marker and a data-ts unix timestamp per row. A CSV twin
     (price-today.csv) exists but its range columns are UNRELIABLE for
     chicks (e.g. white chick farm 10-10.5 / consumer 15-24 comes out as
     10.00, 24.00, 15.00), so the HTML tables are the source of truth and
     the CSV is used ONLY for the per-item date column.
  2. أسعار كوم (COMPLEMENT, per-company detail)
     https://theprice1.com/broiler-feed-price/   (feed per company + raw materials)
     https://theprice1.com/white-chick-prices-today/ (chicks per company + by type)
     WordPress TablePress tables; matched by HEADER TEXT, never by table id,
     so a renumbered table does not silently break the parse.

Usage (run from the working copy root):
    python3 scripts/fetch-prices.py [--out prices.json]
Environment overrides (for testing / cron):
    PRICES_DWAJN_URL, PRICES_DWAJN_CSV_URL, PRICES_FEED_URL, PRICES_CHICKS_URL

Behaviour / guarantees:
  - NEVER invents a price. A missing value is null in prices.json, and the
    app renders it as "—".
  - FAILS LOUDLY: exit code 1 (and a clear log line per failure) if a page
    is unreachable or a section parses to zero rows.
  - STALE-KEEP: if a whole category fails but a previous prices.json exists,
    that category keeps its previous values, is marked stale=true and keeps
    its old updated_at; the file is still written (best effort) and the exit
    code stays 1 so the cron can alert. If there is no previous file at all
    and a category fails, that category is an empty list marked stale.
  - SNAPSHOT (prices-prev.json): the change column (▲/▼/⏹ + amount) is
    computed by THIS script against yesterday's prices, not copied from
    whatever the source pages happen to publish. prices-prev.json holds
    the last run of a previous date; on a date rollover the previous
    prices.json becomes the snapshot, same-day runs keep it. Ranges
    compare on their LOWER bound. A row missing from the snapshot gets
    change=null (renders ⏹). No snapshot yet (first run) keeps the
    source-published indicator.
  - Numbers: a single printed number is stored as a number; a printed range
    is stored as a string exactly as printed (e.g. "65 – 66"); missing is null.
  - Only the Python standard library is used (urllib + html.parser + csv),
    so the script runs on any machine with python3, no pip installs.

Automatic refresh (GitHub Actions — no manual job, no daily cron):
  .github/workflows/update-prices.yml runs this script HOURLY (cron
  "0 * * * *", plus workflow_dispatch for a manual run) on GitHub's own
  runners and commits prices.json AND prices-prev.json ONLY when either
  actually changed.
  The app fetches prices.json with cache:'no-store' whenever the prices
  screen opens while online, so a client opening الأسعار gets today's
  prices automatically; offline the app renders the saved copy with its
  date. If the script exits non-zero the workflow step fails and nothing
  is committed. The manual steps below are only a fallback if Actions
  is ever disabled.
  Fallback (manual): run `python3 scripts/fetch-prices.py`, sanity-check
  prices.json (must parse as JSON, "date" must be today; spot-check 2-3
  values against the live pages), then commit prices.json to
  spiremedicinetrading/spire-poultry-intelligence on branch main (small
  file, ~15 KB — the old HTTP 413 problem only ever affected the ~7 MB
  index.html), and verify the live file shows today's "date".
  NOTE: updated_at is a full Cairo ISO timestamp (e.g.
  "2026-12-07T11:54:20+02:00") and is only bumped when the prices
  actually change — an unchanged run keeps the previous timestamp so the
  hourly workflow does not commit a new file every hour for nothing.
  NOTE: the service worker does NOT precache prices.json; it fetches it
  network-first with a cache fallback, so a new commit reaches users on
  their next online load without any app release.
"""

import csv
import io
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

try:
    from zoneinfo import ZoneInfo
    CAIRO = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover - very old python
    from datetime import timezone as _tz
    from datetime import timedelta as _td
    CAIRO = _tz(_td(hours=2))

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0 Safari/537.36"}

DWAJN_URL = os.environ.get("PRICES_DWAJN_URL",
                           "https://www.dwajntoday.com/price-today")
DWAJN_CSV_URL = os.environ.get("PRICES_DWAJN_CSV_URL",
                               "https://www.dwajntoday.com/price-today.csv")
FEED_URL = os.environ.get("PRICES_FEED_URL",
                          "https://theprice1.com/broiler-feed-price/")
CHICKS_URL = os.environ.get("PRICES_CHICKS_URL",
                            "https://theprice1.com/white-chick-prices-today/")

ERRORS = []


def log(msg):
    print("[fetch-prices] " + msg, file=sys.stderr)


def fail(msg):
    ERRORS.append(msg)
    log("ERROR: " + msg)


# ---------------------------------------------------------------- fetch

def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001 - report and retry once
            log("fetch attempt %d failed for %s: %s" % (attempt, url, e))
    return None


# ---------------------------------------------------------------- helpers

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def clean(s):
    if s is None:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.translate(AR_DIGITS)
    s = s.replace("\u00a0", " ").replace("–", "–")
    return re.sub(r"\s+", " ", s).strip()


def parse_num(s):
    """'22,750' -> 22750 ; '17.00' -> 17 ; '65 – 66' -> None (a range)."""
    s = clean(s)
    if not s or s in ("—", "-", "–", ".."):
        return None
    if re.search(r"[–-]", s) and re.search(r"\d", s):
        return None  # a range, not a single number
    s2 = s.replace(",", "").replace("ج", "").strip()
    try:
        v = float(s2)
    except ValueError:
        return None
    return int(v) if v == int(v) else v


def parse_cell(s):
    """A price cell: single number -> number, range -> printed string, empty -> None."""
    s = clean(s)
    if not s or s in ("—", "-", "–"):
        return None
    n = parse_num(s)
    if n is not None:
        return n
    return s  # range string, kept exactly as printed


def parse_change_indicator(s):
    """'⏫1.00' -> ('up', 1.0) ; '⏬0.50' -> ('down', 0.5) ; '⏹' -> ('same', None)."""
    s = clean(s)
    if "⏫" in s or "▲" in s:
        m = re.search(r"(\d+(?:\.\d+)?)", s)
        return ("up", float(m.group(1)) if m else None)
    if "⏬" in s or "▼" in s:
        m = re.search(r"(\d+(?:\.\d+)?)", s)
        return ("down", float(m.group(1)) if m else None)
    return ("same", None)



# ---------------------------------------------------------------- snapshot change math

def _num(v):
    """int when integral (1.0 -> 1), else the float as-is."""
    if isinstance(v, float) and v == int(v):
        return int(v)
    return v


def range_bounds(v):
    """'65 – 66' -> (65, 66); '22,500 – 25,900' -> (22500, 25900).
    A single number, null or a non-range string -> None."""
    if v is None or isinstance(v, (int, float)):
        return None
    s = clean(v)
    parts = re.split(r"[–-]", s)
    if len(parts) != 2:
        return None
    lo, hi = parse_num(parts[0]), parse_num(parts[1])
    if lo is None or hi is None:
        return None
    return (lo, hi)


def primary_value(row):
    """The single price a row's change is measured on: the farm price
    first, else the consumer price (rows that only publish one)."""
    if not isinstance(row, dict):
        return None
    v = row.get("farm")
    if v is None:
        v = row.get("consumer")
    return v


def snapshot_change(new_v, old_v):
    """(change, change_dir, prev) of new_v vs the snapshot value old_v.
    RANGE RULE (documented, deterministic): ranges are compared on their
    LOWER bound — the floor price is the quoted entry price. A move of
    the upper bound alone shows 'same'. Single numbers compare directly.
    Missing either side, or a range-vs-single mismatch -> (None, 'same').
    prev is always the snapshot value used for the comparison."""
    if new_v is None or old_v is None:
        return (None, "same", old_v)
    nb, ob = range_bounds(new_v), range_bounds(old_v)
    if nb is not None or ob is not None:
        if nb is None or ob is None:
            return (None, "same", old_v)
        diff = _num(nb[0] - ob[0])
        if diff > 0:
            return (diff, "up", old_v)
        if diff < 0:
            return (_num(-diff), "down", old_v)
        return (None, "same", old_v)
    if not isinstance(new_v, (int, float)) or not isinstance(old_v, (int, float)):
        return (None, "same", old_v)
    diff = _num(new_v - old_v)
    if diff > 0:
        return (diff, "up", old_v)
    if diff < 0:
        return (_num(-diff), "down", old_v)
    return (None, "same", old_v)


def select_snapshot(old, snap, today):
    """Pick the snapshot this run compares against, and what (if anything)
    to write back to prices-prev.json. Returns (snap_to_use, snap_write):
      - date rollover (old prices.json dated a previous day): the old file
        IS the snapshot (yesterday's prices) and is written to
        prices-prev.json. snap_to_use = old, snap_write = old.
      - same-day run: keep the existing snapshot file untouched.
        snap_to_use = snap, snap_write = None.
      - no old file and no snapshot: first run, no comparison possible.
        (None, None) — the caller keeps the source-published indicator.
    The snapshot is NEVER written from this run's fresh data, so a
    stale-kept category (kept values from an earlier fetch) cannot
    corrupt it."""
    if isinstance(old, dict) and old.get("date") and old.get("date") != today:
        return (old, old)
    if isinstance(snap, dict):
        return (snap, None)
    return (None, None)


def _snap_index_for(rows, key_fn, primary_fn):
    idx = {}
    for row in (rows or []):
        if isinstance(row, dict) and row.get("name"):
            idx[key_fn(row)] = primary_fn(row)
    return idx


def _apply_rows(rows, snap_idx, key_fn, primary_fn):
    for row in (rows or []):
        if not isinstance(row, dict) or not row.get("name"):
            continue
        old_v = snap_idx.get(key_fn(row))
        new_v = primary_fn(row)
        chg, direction, prev = snapshot_change(new_v, old_v)
        row["change"] = chg
        row["change_dir"] = direction
        if old_v is not None:
            # prev = the snapshot value the comparison used (farm-first).
            row["prev"] = prev
        # else: no snapshot value -> never invent a change; keep the
        # source-supplied prev (or null) for the السابق column.


def apply_snapshot_changes(data, snap):
    """Overwrite every row's change/change_dir/prev from the snapshot.
    Keys: items/ranges/raw materials by normalised name; feed companies by
    name; chicks companies by name + breed (مزارع ديارنا has many rows).
    Rows missing from the snapshot get change=None / dir 'same' (the app
    renders that as ⏹, exactly today's null-change behaviour) and keep
    their source prev. Stale-kept categories compare normally: their kept
    values are what the app displays, and the snapshot is only ever
    written from the previous prices.json, never from fresh data."""
    if not isinstance(data, dict) or not isinstance(snap, dict):
        return

    def name_key(r):
        return norm_name(r.get("name") or "")

    def company_key(r):
        return norm_name(r.get("name") or "") + "\x00" + (r.get("breed") or "")

    def company_primary(r):
        v = r.get("starter")
        return v if v is not None else r.get("price")

    pairs = [
        ("meat", "items", name_key, primary_value),
        ("eggs", "items", name_key, primary_value),
        ("feed", "ranges", name_key, primary_value),
        ("feed", "companies", name_key, company_primary),
        ("chicks", "by_type", name_key, primary_value),
        ("chicks", "companies", company_key, company_primary),
        ("feed", "raw_materials", name_key, lambda r: r.get("price")),
    ]
    for cat_key, section, key_fn, primary_fn in pairs:
        new_cat = data.get(cat_key)
        old_cat = snap.get(cat_key)
        if not isinstance(new_cat, dict) or not isinstance(old_cat, dict):
            continue
        idx = _snap_index_for(old_cat.get(section) or [], key_fn, primary_fn)
        _apply_rows(new_cat.get(section) or [], idx, key_fn, primary_fn)

def norm_name(s):
    """Normalise an item name for cross-source matching."""
    s = clean(s)
    s = re.sub(r"^سعر\s+", "", s)
    s = re.sub(r"\s*اليوم\s*$", "", s)
    s = re.sub(r"/.*$", "", s)  # drop trailing "/كيلو" unit
    return re.sub(r"\s+", " ", s).strip()


def strip_prefix(s, prefixes):
    s = clean(s)
    for p in prefixes:
        if s.startswith(p):
            return s[len(p):].strip()
    return s


def ts_to_date(ts):
    try:
        return datetime.fromtimestamp(int(ts), tz=CAIRO).date().isoformat()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- HTML tables

class TableParser(HTMLParser):
    """Collects <table> elements as {headers, rows}; each cell is raw inner HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self._in_table = False
        self._in_thead = False
        self._in_tbody = False
        self._in_cell = False
        self._cell = None
        self._row = None
        self._headers = None
        self._rows = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._in_table = True
            self._headers = []
            self._rows = []
        elif tag == "thead" and self._in_table:
            self._in_thead = True
        elif tag == "tbody" and self._in_table:
            self._in_tbody = True
        elif tag == "tr" and self._in_table:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._in_cell = True
            self._cell = {"tag": tag, "attrs": dict(attrs), "html": ""}
        elif self._in_cell:
            self._cell["html"] += self.get_starttag_text() or ""

    def handle_endtag(self, tag):
        if tag == "table" and self._in_table:
            self.tables.append({"headers": self._headers, "rows": self._rows})
            self._in_table = False
        elif tag == "thead":
            self._in_thead = False
        elif tag == "tbody":
            self._in_tbody = False
        elif tag == "tr" and self._row is not None:
            if self._in_thead:
                self._headers = self._row
            elif self._row:
                self._rows.append(self._row)
            self._row = None
        elif tag in ("td", "th") and self._in_cell:
            self._row.append(self._cell)
            self._in_cell = False
            self._cell = None
        elif self._in_cell:
            self._cell["html"] += "</%s>" % tag

    def handle_data(self, data):
        if self._in_cell:
            self._cell["html"] += data


def cell_text(cell):
    return clean(cell["html"]) if cell else ""


def table_by_headers(tables, wanted):
    """Find a table whose cleaned headers equal `wanted` (list of strings).
    Trailing empty header cells (TablePress sometimes emits a stray empty
    <td> in the header row, e.g. the ديارنا table) are ignored."""
    for t in tables:
        heads = [cell_text(c) for c in t["headers"]]
        while heads and heads[-1] == "":
            heads.pop()
        if heads == wanted:
            return t
    return None


# ---------------------------------------------------------------- دواجن توداي

def parse_dwajn(html, csv_dates):
    """Parse the dwajn ledger tables. Returns dict section -> [items].
    Sections are <section class="panel t-cat" id="c-..."> blocks; the id is
    the stable anchor (c-live-chicken, c-eggs, c-chicks, c-feed)."""
    section_key = {
        "c-live-chicken": "meat",
        "c-eggs": "eggs",
        "c-chicks": "chicks_by_type",
        "c-feed": "feed_ranges",
    }
    sections = []
    for m in re.finditer(
            r'<section[^>]*id="(c-[a-z-]+)"[^>]*>(.*?)</section>',
            html, re.S):
        key = section_key.get(m.group(1))
        if key:
            sections.append((key, m.group(2)))
    if not sections:
        fail("دواجن توداي: no ledger sections found (page structure changed?)")
        return {}

    out = {}
    for key, body in sections:
        items = []
        tb = re.search(r"<tbody>(.*?)</tbody>", body, re.S)
        if not tb:
            continue
        for rm in re.finditer(r"<tr[^>]*>(.*?)</tr>", tb.group(1), re.S):
            row = rm.group(1)
            # name cell: <th scope="row"><a ...>NAME <small>/unit</small></a></th>
            nm = re.search(r"<th[^>]*>(.*?)</th>", row, re.S)
            if not nm:
                continue
            name_html = nm.group(1)
            unit_m = re.search(r"<small>(.*?)</small>", name_html, re.S)
            unit = clean(unit_m.group(1)).lstrip("/") if unit_m else None
            name = norm_name(re.sub(r"<small>.*?</small>", "", name_html, flags=re.S))
            cells = {}
            for cm in re.finditer(
                    r"<td[^>]*data-l=\"([^\"]*)\"[^>]*>(.*?)</td>", row, re.S):
                cells[cm.group(1)] = cm.group(2)
            farm = parse_cell(cells.get("المزرعة / الجملة", ""))
            consumer = parse_cell(cells.get("المستهلك", ""))
            prev = parse_cell(cells.get("السعر السابق", ""))
            week = parse_cell(cells.get("من أسبوع", ""))
            chg_html = cells.get("التغيّر", "")
            cls = re.search(r'class="chg\s+(\w+)"', chg_html)
            direction = {"up": "up", "down": "down"}.get(
                cls.group(1) if cls else "", "same")
            chg_txt = clean(chg_html)
            chg_amt = None
            mm = re.search(r"(\d+(?:\.\d+)?)\s*ج", chg_txt)
            if mm:
                chg_amt = float(mm.group(1))
                chg_amt = int(chg_amt) if chg_amt == int(chg_amt) else chg_amt
            ts_m = re.search(r'data-ts="(\d+)"', cells.get("آخر تحديث", ""))
            updated = ts_to_date(ts_m.group(1)) if ts_m else csv_dates.get(name)
            items.append({
                "name": name, "unit": unit, "farm": farm, "consumer": consumer,
                "prev": prev, "week_ago": week, "change": chg_amt,
                "change_dir": direction, "updated": updated,
            })
        out[key] = items
        log("دواجن توداي: section %s -> %d rows" % (key, len(items)))
    return out


def parse_dwajn_csv(text):
    """Per-item dates only (the CSV range columns are unreliable for chicks)."""
    dates = {}
    try:
        rdr = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        for row in rdr:
            name = norm_name(row.get("الصنف", ""))
            date = (row.get("التاريخ", "") or "").strip()
            if name and re.match(r"\d{4}-\d{2}-\d{2}", date):
                dates[name] = date
    except Exception as e:  # noqa: BLE001
        log("CSV parse warning: %s" % e)
    return dates


# ---------------------------------------------------------------- أسعار كوم

def parse_price1_feed(html):
    """Feed page: companies table + raw-materials table."""
    p = TableParser()
    p.feed(html)
    companies, raw = [], []
    t = table_by_headers(p.tables, ["الشركة", "بادئ 23%", "نامى 21%",
                                    "ناهى 19%", "بادى نامى", "مؤشر السعر"])
    if t is None:
        fail("أسعار كوم (علف): companies table not found by headers")
    else:
        for r in t["rows"]:
            if len(r) < 5:
                continue
            name = strip_prefix(cell_text(r[0]), ["سعر علف "])
            if not name:
                continue
            vals = [parse_num(cell_text(r[i])) for i in (1, 2, 3, 4)]
            if all(v is None for v in vals):
                continue  # footer/note row, not a company
            d, a = parse_change_indicator(cell_text(r[5]) if len(r) > 5 else "")
            companies.append({
                "name": name,
                "starter": vals[0],
                "grower": vals[1],
                "finisher": vals[2],
                "starter_grower": vals[3],
                "change": a, "change_dir": d,
            })
    t = table_by_headers(p.tables, ["الصنف", "السعر", "المؤشر"])
    if t is None:
        fail("أسعار كوم (علف): raw-materials table not found by headers")
    else:
        for r in t["rows"]:
            if len(r) < 2:
                continue
            name = cell_text(r[0])
            price = parse_num(cell_text(r[1]))
            if not name or price is None:
                continue  # footer/note row, not a material
            raw.append({"name": name, "price": price,
                        "unit": "طن"})
    log("أسعار كوم (علف): %d companies, %d raw materials"
        % (len(companies), len(raw)))
    return companies, raw


def parse_price1_chicks(html):
    """Chicks page: by-type ranges, per-company table, ديارنا table."""
    p = TableParser()
    p.feed(html)
    by_type, companies = [], []
    t = table_by_headers(p.tables, ["نوع الكتكوت", "أقل سعر", "أعلى سعر",
                                    "المؤشر"])
    if t is None:
        fail("أسعار كوم (كتاكيت): by-type table not found by headers")
    else:
        for r in t["rows"]:
            if len(r) < 3:
                continue
            name = cell_text(r[0])
            lo, hi = parse_num(cell_text(r[1])), parse_num(cell_text(r[2]))
            if not name or (lo is None and hi is None):
                continue
            d, a = parse_change_indicator(cell_text(r[3]) if len(r) > 3 else "")
            rng = None
            if lo is not None and hi is not None and lo != hi:
                rng = "%s – %s" % (format_num(lo), format_num(hi))
            elif lo is not None:
                rng = lo
            by_type.append({"name": name, "unit": "كتكوت", "farm": rng,
                            "consumer": None, "prev": None, "week_ago": None,
                            "change": a, "change_dir": d, "updated": None})
    t = table_by_headers(p.tables, ["أسم الشركة", "النوع", "السعر",
                                    "مؤشر الأسعار"])
    if t is None:
        fail("أسعار كوم (كتاكيت): companies table not found by headers")
    else:
        for r in t["rows"]:
            if len(r) < 3:
                continue
            name = strip_prefix(cell_text(r[0]),
                                ["سعر كتكوت ", "كتكوت ", "سعر "])
            breed = cell_text(r[1]) or None
            price = parse_num(cell_text(r[2]))
            if not name or price is None:
                continue
            d, a = parse_change_indicator(cell_text(r[3]) if len(r) > 3 else "")
            companies.append({"name": name, "breed": breed, "price": price,
                              "change": a, "change_dir": d})
    # ديارنا single-company table (headers: الصنف / الاستلام من المنفذ;
    # the header row also carries a stray empty <td>, and the first body
    # row is a sub-header with an empty name — both are skipped)
    t = table_by_headers(p.tables, ["الصنف", "الاستلام من المنفذ"])
    if t is not None:
        for r in t["rows"]:
            if len(r) < 2:
                continue
            name = cell_text(r[0])
            price = parse_num(cell_text(r[1]))
            if not name or price is None:
                continue
            d, a = parse_change_indicator(cell_text(r[2]) if len(r) > 2 else "")
            companies.append({"name": "مزارع ديارنا", "breed": name,
                              "price": price, "change": a,
                              "change_dir": d})
    log("أسعار كوم (كتاكيت): %d companies, %d by-type rows"
        % (len(companies), len(by_type)))
    return companies, by_type


def format_num(v):
    if isinstance(v, float) and v == int(v):
        v = int(v)
    return "{:,}".format(v)


# ---------------------------------------------------------------- build

def merge_by_type(dwajn_rows, p1_rows, today):
    """دواجن توداي is primary; add أسعار كوم-only types."""
    out = list(dwajn_rows or [])
    seen = {norm_name(r["name"]) for r in out}
    for r in p1_rows or []:
        if norm_name(r["name"]) not in seen:
            r = dict(r)
            r["updated"] = today
            out.append(r)
            seen.add(norm_name(r["name"]))
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None,
                    help="output prices.json path (default: prices.json next "
                         "to the repo root, i.e. parent of scripts/)")
    args = ap.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))
    out_path = args.out or os.path.join(os.path.dirname(here), "prices.json")

    now = datetime.now(tz=CAIRO)
    today = now.date().isoformat()
    updated_at = now.isoformat(timespec="seconds")

    old = None
    if os.path.exists(out_path):
        try:
            old = json.load(open(out_path, encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log("previous prices.json unreadable (%s); starting fresh" % e)

    def old_cat(key):
        if isinstance(old, dict) and isinstance(old.get(key), dict):
            return old[key]
        return None

    data = {
        "schema": 1,
        "updated_at": updated_at,
        "date": today,
        "sources": ["دواجن توداي", "أسعار كوم"],
        "source_urls": {
            "دواجن توداي": DWAJN_URL,
            "أسعار كوم": FEED_URL,
        },
    }

    # ---- دواجن توداي (primary: meat, eggs, chicks by type, feed ranges)
    dw = {}
    dw_html = fetch(DWAJN_URL)
    csv_dates = {}
    if dw_html is None:
        fail("دواجن توداي page unreachable: " + DWAJN_URL)
    else:
        csv_text = fetch(DWAJN_CSV_URL)
        if csv_text is not None:
            csv_dates = parse_dwajn_csv(csv_text)
        else:
            log("WARNING: دواجن توداي CSV unreachable; per-item dates fall "
                "back to row timestamps / today")
        dw = parse_dwajn(dw_html, csv_dates)

    # ---- أسعار كوم (feed companies + raw materials; chicks companies + by type)
    feed_companies, raw_materials = [], []
    feed_html = fetch(FEED_URL)
    if feed_html is None:
        fail("أسعار كوم feed page unreachable: " + FEED_URL)
    else:
        feed_companies, raw_materials = parse_price1_feed(feed_html)

    chick_companies, chick_by_type_p1 = [], []
    chicks_html = fetch(CHICKS_URL)
    if chicks_html is None:
        fail("أسعار كوم chicks page unreachable: " + CHICKS_URL)
    else:
        chick_companies, chick_by_type_p1 = parse_price1_chicks(chicks_html)

    # ---- assemble categories, stale-keeping per category
    def cat(key, fresh, stale_ok=True):
        """fresh: dict payload or None. Returns payload with stale flag."""
        if fresh is not None:
            fresh = dict(fresh)
            fresh["stale"] = False
            return fresh
        prev = old_cat(key)
        if prev is not None and stale_ok:
            prev = dict(prev)
            prev["stale"] = True
            log("category %s kept stale from %s"
                % (key, prev.get("updated_at", "?")))
            return prev
        fail("category %s has no fresh data and no previous file" % key)
        return {"stale": True, "updated_at": updated_at,
                "items": [], "companies": [], "by_type": [],
                "ranges": [], "raw_materials": []}

    meat_rows = dw.get("meat") or []
    eggs_rows = dw.get("eggs") or []
    data["meat"] = cat("meat", {
        "source": "دواجن توداي", "updated_at": updated_at,
        "items": meat_rows} if meat_rows else None)
    data["eggs"] = cat("eggs", {
        "source": "دواجن توداي", "updated_at": updated_at,
        "items": eggs_rows} if eggs_rows else None)

    feed_ranges = []
    for r in (dw.get("feed_ranges") or []):
        # dwajn feed rows carry farm ranges; raw materials live in their own list
        if r["name"] in ("الذرة الصفراء", "كسب الصويا", "النخالة (الردة)"):
            continue
        feed_ranges.append(r)
    data["feed"] = cat("feed", {
        "source": "أسعار كوم + دواجن توداي", "updated_at": updated_at,
        "companies": feed_companies, "ranges": feed_ranges,
        "raw_materials": raw_materials}
        if (feed_companies or feed_ranges) else None)

    by_type = merge_by_type(dw.get("chicks_by_type") or [],
                            chick_by_type_p1, today)
    data["chicks"] = cat("chicks", {
        "source": "أسعار كوم + دواجن توداي", "updated_at": updated_at,
        "companies": chick_companies, "by_type": by_type}
        if (chick_companies or by_type) else None)

    # sanity: a category that parsed to zero rows is a failure, already logged
    for key in ("meat", "eggs"):
        if not data[key].get("items"):
            fail("category %s parsed to zero rows" % key)
    if not data["feed"].get("companies") and not data["feed"].get("ranges"):
        fail("category feed parsed to zero rows")
    if not data["chicks"].get("companies") and not data["chicks"].get("by_type"):
        fail("category chicks parsed to zero rows")


    # ---- snapshot (prices-prev.json): yesterday's prices, for OUR OWN
    # change math. Rollover: when the previous prices.json is dated a
    # previous day it becomes the snapshot; same-day runs keep the
    # existing snapshot. No snapshot yet (first run) -> keep the
    # source-published change indicator exactly as before.
    prev_path = os.path.join(os.path.dirname(out_path), "prices-prev.json")
    snap = None
    if os.path.exists(prev_path):
        try:
            snap = json.load(open(prev_path, encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log("previous snapshot unreadable (%s); ignoring" % e)
    snap_to_use, snap_write = select_snapshot(old, snap, today)
    if snap_to_use is not None:
        apply_snapshot_changes(data, snap_to_use)
        log("change column computed vs snapshot dated %s"
            % (snap_to_use.get("date") or "?"))
    if snap_write is not None:
        with open(prev_path, "w", encoding="utf-8") as f:
            json.dump(snap_write, f, ensure_ascii=False, indent=1)
            f.write("\n")
        log("wrote snapshot %s (date=%s)"
            % (prev_path, snap_write.get("date")))

    # ---- only bump the timestamp when the prices actually changed:
    # an unchanged run keeps the previous updated_at/date (top-level and
    # per category) so the hourly workflow's git-diff check stays empty
    # and no pointless commit is made every hour for nothing.
    if old is not None:
        def _strip_ts(o):
            if isinstance(o, dict):
                return {k: _strip_ts(v) for k, v in o.items()
                        if k not in ("updated_at", "date")}
            if isinstance(o, list):
                return [_strip_ts(v) for v in o]
            return o
        if _strip_ts(data) == _strip_ts(old):
            data["updated_at"] = old.get("updated_at", updated_at)
            data["date"] = old.get("date", today)
            for _k in ("meat", "eggs", "feed", "chicks"):
                if isinstance(old.get(_k), dict) and old[_k].get("updated_at"):
                    data[_k]["updated_at"] = old[_k]["updated_at"]
            log("prices unchanged since %s — keeping old timestamp"
                % data["updated_at"])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    log("wrote %s (%d bytes) date=%s errors=%d"
        % (out_path, os.path.getsize(out_path), today, len(ERRORS)))
    if ERRORS:
        for e in ERRORS:
            log("FAILED: " + e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
