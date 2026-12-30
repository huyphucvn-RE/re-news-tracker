#!/usr/bin/env python3
"""Real Estate News Tracker, v1.

Pure Python standard library, no installs needed.

    python3 tracker.py            # fetch feeds once, then open the app at http://localhost:8765
    python3 tracker.py fetch      # fetch feeds only (good for a scheduled task)
    python3 tracker.py serve      # open the app without fetching
    python3 tracker.py phone      # also reachable from your phone on the same Wi-Fi
    python3 tracker.py background # no window; used by start-at-login
    python3 tracker.py export     # write articles.csv

The app fetches again automatically every 60 minutes while it is open.
"""
import csv
import email.utils
import html
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import comps
import insights
import rates
import tagger
import trackers

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "articles.db")
SOURCES_PATH = os.path.join(HERE, "sources.json")
PORT = int(os.environ.get("PORT", "8765"))
REFRESH_MINUTES = 60
UA = "Mozilla/5.0 (compatible; RE-News-Tracker/1.0)"

_lock = threading.Lock()
VN_TZ = timezone(timedelta(hours=7))
PHONE_URL = ""


# ---------------------------------------------------------------- storage
def db():
    con = sqlite3.connect(DB_PATH, timeout=60)  # page readers check known links from worker threads
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY,
            url TEXT UNIQUE,
            title TEXT,
            summary TEXT,
            source TEXT,
            lang TEXT,
            published TEXT,
            fetched TEXT,
            segments TEXT,
            signals TEXT,
            score INTEGER,
            starred INTEGER DEFAULT 0,
            note TEXT DEFAULT '',
            provinces TEXT DEFAULT '',
            promo INTEGER DEFAULT 0,
            official INTEGER DEFAULT 0,
            relevance TEXT DEFAULT 'core',
            dup_of INTEGER
        );
        CREATE TABLE IF NOT EXISTS prices (
            id INTEGER PRIMARY KEY,
            article_id INTEGER,
            kind TEXT, value REAL, value_high REAL, currency TEXT, unit TEXT, per TEXT, label TEXT,
            province TEXT, segment TEXT, snippet TEXT
        );
        CREATE TABLE IF NOT EXISTS legal (
            article_id INTEGER PRIMARY KEY,
            doc_type TEXT, doc_no TEXT, other_docs TEXT, topics TEXT, effective TEXT, change TEXT, draft INTEGER
        );
        CREATE TABLE IF NOT EXISTS mostread (
            url TEXT, paper TEXT, list TEXT, rank INTEGER, seen TEXT,
            PRIMARY KEY (url, list, seen)
        );
        CREATE TABLE IF NOT EXISTS facts (
            id INTEGER PRIMARY KEY, article_id INTEGER, kind TEXT, key TEXT, name TEXT, stage TEXT,
            province TEXT, data TEXT, snippet TEXT
        );
        CREATE TABLE IF NOT EXISTS rates (
            id INTEGER PRIMARY KEY, article_id INTEGER, bank TEXT, kind TEXT, term TEXT, rate REAL, rate_high REAL,
            cond TEXT, snippet TEXT
        );
        CREATE TABLE IF NOT EXISTS comp_review (k TEXT PRIMARY KEY, data TEXT, updated TEXT);
        CREATE INDEX IF NOT EXISTS rates_article ON rates(article_id);
        CREATE INDEX IF NOT EXISTS facts_article ON facts(article_id);
        CREATE INDEX IF NOT EXISTS articles_published ON articles(published);
        CREATE INDEX IF NOT EXISTS articles_dup_of ON articles(dup_of);
        CREATE INDEX IF NOT EXISTS prices_article ON prices(article_id);
        CREATE INDEX IF NOT EXISTS mostread_seen ON mostread(seen);
        CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS source_status (
            url TEXT PRIMARY KEY,
            name TEXT,
            last_run TEXT,
            ok INTEGER,
            message TEXT,
            new_items INTEGER
        );
        """
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(articles)")}
    if "provinces" not in cols:  # upgrade a v1.0/v1.1 database, then re-tag old articles
        con.execute("ALTER TABLE articles ADD COLUMN provinces TEXT DEFAULT ''")
        con.execute("ALTER TABLE articles ADD COLUMN promo INTEGER DEFAULT 0")
        con.commit()
        _retag(con)
    if "official" not in cols:
        con.execute("ALTER TABLE articles ADD COLUMN official INTEGER DEFAULT 0")
        con.commit()
    if "types" not in cols:  # v1.7: news types
        con.execute("ALTER TABLE articles ADD COLUMN types TEXT DEFAULT ''")
        con.commit()
        _retag(con)
    if "developers" not in cols:  # v1.6: analyst functions
        con.execute("ALTER TABLE articles ADD COLUMN developers TEXT DEFAULT ''")
        con.execute("ALTER TABLE articles ADD COLUMN events TEXT DEFAULT ''")
        con.execute("ALTER TABLE articles ADD COLUMN analyzed INTEGER DEFAULT 0")
        con.commit()
    if "tags" not in cols:  # v1.8: your own deal tags per article
        con.execute("ALTER TABLE articles ADD COLUMN tags TEXT DEFAULT ''")
        con.commit()
    v = con.execute("SELECT v FROM meta WHERE k='facts_rules'").fetchone()
    if not v or int(v[0]) < trackers.RULES_VERSION:  # (re)build trackers from headlines + summaries
        _refacts(con)
    if "relevance" not in cols:  # v1.4: relevance gate + duplicate detection
        con.execute("ALTER TABLE articles ADD COLUMN relevance TEXT DEFAULT 'core'")
        con.execute("ALTER TABLE articles ADD COLUMN dup_of INTEGER")
        con.commit()
        _retag(con)
        _dedupe_all(con)
    _redevelop(con)
    if not con.execute("SELECT 1 FROM meta WHERE k='fix_short_tz'").fetchone():
        _fix_short_tz(con)
    if not con.execute("SELECT 1 FROM meta WHERE k='official_boost'").fetchone():  # v1.11: official sources rank first
        _retag(con)
        con.execute("INSERT OR REPLACE INTO meta (k,v) VALUES ('official_boost','1')")
        con.commit()
    if not con.execute("SELECT 1 FROM meta WHERE k='price_decimals'").fetchone():
        _fix_price_decimals(con)
    v = con.execute("SELECT v FROM meta WHERE k='rates_rules'").fetchone()
    if not v or int(v[0]) < rates.RULES_VERSION:
        _rerates(con)
    if not con.execute("SELECT 1 FROM meta WHERE k='fix_dec27'").fetchone():
        _fix_dec27(con)
    return con


def _fix_short_tz(con):
    """One-off repair (v1.10): Báo Xây dựng feeds write times as "+07", which was read as
    7 minutes ahead of UTC instead of 7 hours, so their articles showed up to 7 hours in the
    future and jumped to the top of the lists. Shift the stored times back."""
    rows = con.execute("SELECT id, published, fetched FROM articles WHERE source LIKE 'Báo Xây dựng%' "
                       "AND published<>fetched").fetchall()
    for r in rows:
        try:
            d = datetime.fromisoformat(r["published"]) + timedelta(minutes=7) - timedelta(hours=7)
        except Exception:
            continue
        con.execute("UPDATE articles SET published=? WHERE id=?", (d.isoformat(), r["id"]))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('fix_short_tz', ?)", (str(len(rows)),))
    con.commit()


def load_sources():
    with open(SOURCES_PATH, encoding="utf-8") as f:
        data = json.load(f)
    for src in data.get("sources", []):
        if src.get("tls_relaxed"):
            _RELAXED_TLS.add(urllib.parse.urlparse(src["url"]).hostname)
    return data


def save_sources(data):
    with open(SOURCES_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- feed parsing
def _text(el, *names):
    for n in names:
        found = el.find(n)
        if found is not None and (found.text or "").strip():
            return found.text.strip()
    return ""


def _strip_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = html.unescape(html.unescape(s))  # some feeds (VietnamBiz) encode letters twice: "&amp;#244;" for "ô"
    return re.sub(r"\s+", " ", s).strip()


def _iso(date_str):
    if not date_str:
        return ""
    # "Thu, 03 Dec 2026 15:07:00 +07" (Báo Xây dựng): a two-digit offset means hours, not minutes
    date_str = re.sub(r"(:\d\d )([+-]\d\d)$", r"\1\g<2>00", date_str.strip())  # RFC 822 style
    date_str = re.sub(r"(T\d\d:\d\d(?::\d\d(?:\.\d+)?)?)([+-]\d\d)$", r"\1\2:00", date_str)  # ISO style
    try:
        return email.utils.parsedate_to_datetime(date_str).astimezone(timezone.utc).isoformat()
    except Exception:
        pass
    try:
        d = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=VN_TZ)
        return d.astimezone(timezone.utc).isoformat()
    except Exception:
        pass
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M"):  # Tuoi Tre feed uses 11/16/2026 9:54:00 PM
        try:
            return datetime.strptime(date_str.strip(), fmt).replace(tzinfo=VN_TZ).astimezone(timezone.utc).isoformat()
        except Exception:
            pass
    return ""


def _not_future(published, now):
    """A publish time more than 15 minutes ahead of now is a time-zone slip on the paper's
    side: read it as Vietnam local time, or use the fetch time if it is still in the future."""
    if not published:
        return now
    try:
        d, n = datetime.fromisoformat(published), datetime.fromisoformat(now)
    except Exception:
        return published
    if d <= n + timedelta(minutes=15):
        return published
    d -= timedelta(hours=7)
    return d.isoformat() if d <= n + timedelta(minutes=15) else now


_BARE_AMP_RE = re.compile(rb"&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#x[0-9a-fA-F]+);)")
_CTRL_RE = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_root(raw: bytes):
    """Parse a feed; if it is not well-formed (bare '&', control characters, HTML entities),
    repair the usual faults and try once more."""
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        head = raw[:600].lstrip().lower()
        if head.startswith(b"<!doctype html") or b"<html" in head:
            raise ValueError("the feed address now returns a web page, not RSS; the paper may have moved its feed")
        fixed = _CTRL_RE.sub(b"", _BARE_AMP_RE.sub(b"&amp;", raw))
        for name, char in (("nbsp", "&#160;"), ("ndash", "&#8211;"), ("mdash", "&#8212;"), ("hellip", "&#8230;"),
                           ("lsquo", "&#8216;"), ("rsquo", "&#8217;"), ("ldquo", "&#8220;"), ("rdquo", "&#8221;")):
            fixed = fixed.replace(b"&" + name.encode() + b";", char.encode())
        return ET.fromstring(fixed)


def parse_feed(raw: bytes):
    """Return a list of {title, url, summary, published} from RSS 2.0 or Atom."""
    root = _xml_root(raw)
    atom = "{http://www.w3.org/2005/Atom}"
    items = []
    for it in root.iter("item"):
        desc = _strip_html(_text(it, "description"))
        items.append({
            "title": _strip_html(_text(it, "title")) or desc[:250],
            "url": _text(it, "link", "guid"),
            "summary": _strip_html(_text(it, "description", "{http://purl.org/rss/1.0/modules/content/}encoded"))[:600],
            "published": _iso(_text(it, "pubDate", "{http://purl.org/dc/elements/1.1/}date")),
        })
    for it in root.iter(atom + "entry"):
        link = ""
        for l in it.findall(atom + "link"):
            if l.get("rel", "alternate") == "alternate":
                link = l.get("href", "")
                break
        items.append({
            "title": _strip_html(_text(it, atom + "title")),
            "url": link,
            "summary": _strip_html(_text(it, atom + "summary", atom + "content"))[:600],
            "published": _iso(_text(it, atom + "published", atom + "updated")),
        })
    return [i for i in items if i["url"] and i["title"]]


_RELAXED_TLS = set()  # hosts whose certificate chain is incomplete (sources.json "tls_relaxed": true)


def _get(url):
    # Công báo TP.HCM links carry raw Vietnamese letters ("quyet-đinh"); percent-encode them
    url = urllib.parse.quote(url, safe=":/?&=%#+,;@!$'()*[]~")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "vi,en;q=0.8"})
    ctx = None
    if urllib.parse.urlparse(url).hostname in _RELAXED_TLS:
        import ssl  # read-only public pages on a government site that doesn't send its full certificate chain
        ctx = ssl._create_unverified_context()
    with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
        raw = r.read()
    # Some sites (Tiền Phong, Znews, Báo Chính phủ, VietnamPlus) send gzip even though we never ask for it
    if raw[:2] == b"\x1f\x8b":
        import gzip
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError):
            pass
    return raw


_A_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
_TITLE_ATTR_RE = re.compile(r"""title\s*=\s*["']([^"']+)["']""", re.I)


def scrape_listing(page_url, raw: bytes, pattern: str, keep_query: bool = False):
    """Find article links on a section page. Returns [{title, url}] in page order.
    keep_query: the site tells documents apart by ?id=... (vanban.chinhphu.vn), so keep the query string."""
    text = raw.decode("utf-8", "replace")
    rx = re.compile(pattern)
    seen, out = {}, []
    for attrs, inner in _A_RE.findall(text):
        m = _HREF_RE.search(attrs)
        if not m:
            continue
        url = urllib.parse.urljoin(page_url, html.unescape(m.group(1))).split("#")[0]
        if not keep_query:
            url = url.split("?")[0]
        if not rx.fullmatch(url):
            continue
        title = _strip_html(inner)
        if len(title) < 20:  # image links / "xem thêm" links: fall back to the title attribute
            t = _TITLE_ATTR_RE.search(attrs)
            title = _strip_html(t.group(1)) if t else title
        if len(title) < 20:
            continue
        if url in seen:
            continue
        seen[url] = True
        out.append({"title": title, "url": url})
    return out


_META_RE = re.compile(r"<meta\b[^>]*>", re.I)


def article_meta(raw: bytes):
    """Pull description and publish time from an article page's meta tags."""
    text = raw.decode("utf-8", "replace")[:200000]
    desc, pub = "", ""
    for tag in _META_RE.findall(text):
        key = re.search(r"""(?:property|name|itemprop)\s*=\s*["']([^"']+)["']""", tag, re.I)
        val = re.search(r"""content\s*=\s*["']([^"']*)["']""", tag, re.I)
        if not key or not val:
            continue
        k, v = key.group(1).lower(), html.unescape(val.group(1))
        if k in ("og:description", "description") and not desc:
            desc = _strip_html(v)
        elif k in ("article:published_time", "datepublished", "pubdate", "og:article:published_time") and not pub:
            pub = _iso(v)
    if not pub:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', text)
        if m:
            pub = _iso(m.group(1))
    return desc[:600], pub


_DATE_PREFIX_RE = re.compile(r"^(\d{1,2}) (\d{1,2}) - (20\d\d)\s+")
MAX_ARTICLE_PAGES_PER_RUN = 25  # scraped sources: how many new article pages to open for summary/date


def _items_for(src):
    if src.get("type") == "html":
        listing = scrape_listing(src["url"], _get(src["url"]), src["pattern"], bool(src.get("keep_query")))
        con = db()
        known = {r[0] for r in con.execute(
            "SELECT url FROM articles WHERE url IN (%s)" % ",".join("?" * len(listing)), [i["url"] for i in listing])} if listing else set()
        con.close()
        items, opened = [], 0
        for it in listing:
            if it["url"] in known:
                continue
            summary, pub = "", ""
            if opened < MAX_ARTICLE_PAGES_PER_RUN:
                opened += 1
                try:
                    summary, pub = article_meta(_get(it["url"]))
                    time.sleep(0.3)  # be polite to the site
                except Exception:
                    pass
            title = it["title"]
            m = _DATE_PREFIX_RE.match(title)  # Sở QH-KT TP.HCM lists "14 4 - 2026 <headline>"
            if m:
                title = title[m.end():]
                if not pub:
                    try:
                        pub = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), 1, tzinfo=timezone.utc).isoformat()
                    except ValueError:
                        pass
            if src.get("title_from_summary") and len(summary) > len(title):
                title = summary[:300]  # vanban.chinhphu.vn lists only "2367/QĐ-TTg 03/12/2026"; the summary names the subject
            items.append({"title": title, "url": it["url"], "summary": summary, "published": pub})
        return items
    return parse_feed(_get(src["url"]))


_RSS_LINK_RE = re.compile(r"""<link\b[^>]*type\s*=\s*["']application/(?:rss|atom)\+xml["'][^>]*>""", re.I)


def _template(url):
    """Turn an article URL into a regex that matches its siblings."""
    u = urllib.parse.urlparse(url)
    parts = []
    for seg in u.path.split("/"):
        if not seg:
            parts.append("")
            continue
        stem, dot, ext = seg.rpartition(".") if "." in seg else (seg, "", "")
        if "-" in stem or re.search(r"\d", stem):
            parts.append(r"[^/]+" + (re.escape("." + ext) if dot else ""))
        else:
            parts.append(re.escape(seg))
    return re.escape(f"{u.scheme}://{u.netloc}") + "/".join(parts)


def detect_source(url):
    """Work out how to read a URL Daniel pastes: RSS feed, page that links a feed, or plain page."""
    raw = _get(url)
    try:
        items = parse_feed(raw)
        if items:
            return {"type": "rss", "url": url, "found": len(items), "sample": [i["title"] for i in items[:5]]}
    except (ET.ParseError, ValueError):  # ValueError: _xml_root says it is a web page; read it as one
        pass
    text = raw.decode("utf-8", "replace")
    for tag in _RSS_LINK_RE.findall(text):
        m = _HREF_RE.search(tag)
        if m:
            feed = urllib.parse.urljoin(url, html.unescape(m.group(1)))
            try:
                items = parse_feed(_get(feed))
                if items:
                    return {"type": "rss", "url": feed, "found": len(items), "sample": [i["title"] for i in items[:5]]}
            except Exception:
                pass
    host = urllib.parse.urlparse(url).netloc
    counts = {}
    for attrs, inner in _A_RE.findall(text):
        m = _HREF_RE.search(attrs)
        if not m:
            continue
        link = urllib.parse.urljoin(url, html.unescape(m.group(1))).split("#")[0].split("?")[0]
        if urllib.parse.urlparse(link).netloc != host or len(_strip_html(inner)) < 25:
            continue
        t = _template(link)
        counts[t] = counts.get(t, 0) + 1
    if not counts:
        raise ValueError("no RSS feed and no article links found on this page")
    pattern = max(counts, key=counts.get)
    if counts[pattern] < 3:
        raise ValueError("couldn't find a clear list of articles on this page; try the paper's section page")
    items = scrape_listing(url, raw, pattern)
    return {"type": "html", "url": url, "pattern": pattern, "found": len(items), "sample": [i["title"] for i in items[:5]]}


MAX_BODIES_PER_RUN = int(os.environ.get("MAX_BODIES", "120"))
WATCHLIST_PATH = os.path.join(HERE, "watchlist.json")


def load_watchlist():
    try:
        with open(WATCHLIST_PATH, encoding="utf-8") as f:
            return json.load(f)["developers"]
    except Exception:
        return list(insights.DEFAULT_WATCHLIST)


def save_watchlist(names):
    with open(WATCHLIST_PATH, "w", encoding="utf-8") as f:
        json.dump({"developers": names}, f, ensure_ascii=False, indent=2)


def _redevelop(con):
    """Look for the current list of developers in the stored headlines and summaries. Runs once per version of the list,
    and once more after older history is merged in."""
    merges = con.execute("SELECT COUNT(*) FROM meta WHERE k LIKE 'merged_%'").fetchone()[0]
    done = f"{insights.DEVELOPER_RULES}.{merges}"
    v = con.execute("SELECT v FROM meta WHERE k='dev_rules'").fetchone()
    if v and v[0] == done:
        return
    recent = _since(30)
    for r in con.execute("SELECT id,title,summary,published,developers,types FROM articles WHERE relevance<>'off' OR official=1").fetchall():
        found = insights.developers(r["title"], r["summary"] or "")
        old = [d for d in (r["developers"] or "").split(",") if d and d not in found]
        # a name found earlier in the full text stays, unless the old rule mixed it up with ordinary words:
        # those recent articles are read again
        keep = [d for d in old if d in insights.DEVELOPERS and d not in insights.DEVELOPERS_RECHECK]
        reread = len(keep) < len(old) and r["published"] >= recent
        devs = ",".join(found + keep)
        if devs != (r["developers"] or "") or reread:
            types = set(filter(None, (r["types"] or "").split(",")))
            types = types | {"developers"} if devs else types
            con.execute("UPDATE articles SET developers=?, types=?, analyzed=CASE WHEN ? THEN 0 ELSE analyzed END WHERE id=?",
                        (devs, ",".join(sorted(types)), reread, r["id"]))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('dev_rules', ?)", (done,))
    con.commit()


def _save_facts(con, article_id, facts):
    con.execute("DELETE FROM facts WHERE article_id=?", (article_id,))
    for f in facts:
        data = {k: v for k, v in f.items() if k not in ("kind", "key", "name", "stage", "province", "snippet") and v not in (None, "")}
        con.execute("INSERT INTO facts (article_id,kind,key,name,stage,province,data,snippet) VALUES (?,?,?,?,?,?,?,?)",
                    (article_id, f["kind"], f.get("key", ""), f.get("name", ""), f.get("stage", ""), f.get("province", ""),
                     json.dumps(data, ensure_ascii=False), f.get("snippet", "")))


def _refacts(con):
    rows = con.execute("SELECT id,title,summary,provinces FROM articles WHERE (relevance<>'off' OR official=1) AND dup_of IS NULL").fetchall()
    for r in rows:
        _save_facts(con, r[0], trackers.extract(r[1], r[2] or "", r[3] or ""))
    # re-read the full text of the last 30 days so the trackers see more than the headline
    con.execute("UPDATE articles SET analyzed=0 WHERE published>=?", (_since(30),))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('facts_rules', ?)", (str(trackers.RULES_VERSION),))
    con.commit()


def _save_rates(con, article_id, title, text):
    con.execute("DELETE FROM rates WHERE article_id=?", (article_id,))
    for x in rates.extract(title, text):
        con.execute("INSERT INTO rates (article_id,bank,kind,term,rate,rate_high,cond,snippet) VALUES (?,?,?,?,?,?,?,?)",
                    (article_id, x["bank"], x["kind"], x["term"], x["rate"], x["rate_high"], x["cond"], x["snippet"]))


def _rerates(con):
    """Read bank rates from stored headlines and summaries; full texts of recent rate articles are read again at the next fetch."""
    for r in con.execute("SELECT id,title,summary FROM articles WHERE relevance<>'off' AND dup_of IS NULL").fetchall():
        _save_rates(con, r[0], r[1], r[2] or "")
    con.execute("UPDATE articles SET analyzed=0 WHERE published>=? AND relevance<>'off' AND dup_of IS NULL AND official=0 AND ("
                + " OR ".join("title LIKE ?" for _ in range(4)) + ")",
                (_since(45), "%ãi suất%", "%ãi vay%", "%vay mua nhà%", "%tiết kiệm%"))
    con.execute("INSERT OR REPLACE INTO meta VALUES ('rates_rules', ?)", (str(rates.RULES_VERSION),))
    con.commit()


def _insert_price(con, article_id, pr, province, segment):
    con.execute("INSERT INTO prices (article_id,kind,value,value_high,currency,unit,per,label,province,segment,snippet)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (article_id, pr["kind"], pr["value"], pr["value_high"], pr["currency"], pr["unit"], pr["per"],
                 pr["label"], province, segment, pr["snippet"]))


def _fix_price_decimals(con):
    """Prices written with a decimal point ("20.47-28.73 triệu") used to be read as 47 and 73: read those sentences again."""
    bad = con.execute("SELECT article_id, snippet, MIN(province) province, MIN(segment) segment FROM prices "
                      "WHERE snippet LIKE '%.%' GROUP BY article_id, snippet").fetchall()
    for r in bad:
        if re.search(r"(?<![\d.])\d{1,3}\.\d{1,2}(?!\d)", r["snippet"]):
            con.execute("DELETE FROM prices WHERE article_id=? AND snippet=?", (r["article_id"], r["snippet"]))
            for pr in insights.extract_prices(r["snippet"]):
                _insert_price(con, r["article_id"], pr, r["province"], r["segment"])
    con.execute("INSERT OR REPLACE INTO meta VALUES ('price_decimals', '1')")
    con.commit()


def _fix_dec27(con):
    """One-off repair of stored rows (27 Dec 2026): headlines with letters encoded twice, deal and budget amounts in USD
    stored 1,000 times too small, shop rents filed as industrial rent, and words mistaken for project or bridge names."""
    bad = con.execute("SELECT id, title, summary FROM articles WHERE title LIKE '%&%;%' OR summary LIKE '%&%;%'").fetchall()
    changed = set()
    for r in bad:
        title, summary = _strip_html(r["title"]), _strip_html(r["summary"])
        if (title, summary) != (r["title"], r["summary"] or ""):
            changed.add(r["id"])
            con.execute("UPDATE articles SET title=?, summary=?, analyzed=CASE WHEN published>=? THEN 0 ELSE analyzed END WHERE id=?",
                        (title, summary, _since(30), r["id"]))
    con.commit()
    if changed:  # the garbled words hid the province, topic and same-story links
        _retag(con, changed)
        leads = {r[0] for r in con.execute("SELECT DISTINCT dup_of FROM articles WHERE dup_of IS NOT NULL")}
        for r in con.execute("SELECT id, title, published FROM articles WHERE official=0 AND dup_of IS NULL AND relevance<>'off' ORDER BY published, id").fetchall():
            if r["id"] in changed and r["id"] not in leads:
                dup = _find_dup(con, r["id"], r["title"], r["published"], earlier_only=True)
                if dup:
                    con.execute("UPDATE articles SET dup_of=? WHERE id=?", (dup, r["id"]))
        con.commit()
    for r in con.execute("SELECT id, kind, name, data, snippet FROM facts").fetchall():
        d = json.loads(r["data"] or "{}")
        usd = r"USD|đô la"
        if r["kind"] == "deal" and re.search(usd + "|won", f"{d.get('value_text')} {r['snippet']}", re.I):
            old = d.get("value_bn")
            bn, t = trackers.money_bn(r["snippet"])
            if not bn and re.search(usd, d.get("value_text") or "", re.I):  # the amount is past the end of the stored sentence
                bn, t = trackers.money_bn(d["value_text"])
            if bn != old:
                d["value_bn"], d["value_text"] = bn, t
                if d.get("price_m2_tr") is not None:
                    d["price_m2_tr"] = round(bn / (d["area_ha"] * 10), 1) if bn and d.get("area_ha") else None
                con.execute("UPDATE facts SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), r["id"]))
        elif r["kind"] == "infra" and re.search(usd, d.get("budget_text") or "", re.I):
            d["budget_bn"], d["budget_text"] = trackers.money_bn(d["budget_text"])
            con.execute("UPDATE facts SET data=? WHERE id=?", (json.dumps(d, ensure_ascii=False), r["id"]))
        name = r["name"] or ""
        if re.sub(r"^(?:KĐT|KDC|Chung cư) ", "", name) in trackers.NOT_A_NAME:
            if r["kind"] == "project":
                con.execute("DELETE FROM facts WHERE id=?", (r["id"],))
            else:
                con.execute("UPDATE facts SET name='' WHERE id=?", (r["id"],))
        elif r["kind"] == "infra" and re.match(r"Cầu ", name) and re.search(r"(?:yêu|nhu|toàn) " + re.escape(name), r["snippet"], re.I) \
                and not re.search(r"(?<!yêu )(?<!nhu )(?<!toàn )" + re.escape(name), r["snippet"], re.I):
            con.execute("DELETE FROM facts WHERE id=?", (r["id"],))
    for r in con.execute("SELECT id, value, currency, per, snippet FROM prices WHERE kind='industrial rent'").fetchall():
        for p in insights.extract_prices(r["snippet"]):
            if (p["value"], p["currency"], p["per"]) == (r["value"], r["currency"], r["per"]):
                con.execute("UPDATE prices SET kind=? WHERE id=?", (p["kind"], r["id"]))
                break
    con.execute("INSERT OR REPLACE INTO meta VALUES ('fix_dec27', '1')")
    con.commit()


def _body(url):
    try:
        return insights.article_text(_get(url))
    except Exception:
        return ""


def analyze_pending(limit=None, con=None):
    """Read the full text of relevant, not-yet-analysed articles and extract prices,
    legal documents and developer news. Runs after every fetch."""
    from concurrent.futures import ThreadPoolExecutor
    own = con is None
    con = con or db()
    rows = con.execute(
        "SELECT * FROM articles WHERE analyzed=0 AND (relevance<>'off' OR official=1) AND dup_of IS NULL "
        "ORDER BY published DESC LIMIT ?", (limit or MAX_BODIES_PER_RUN,)).fetchall()
    # official items: the RSS description already holds the document text; news: open the article
    with ThreadPoolExecutor(max_workers=8) as pool:
        bodies = list(pool.map(lambda r: "" if r["official"] else _body(r["url"]), rows))
    for r, body in zip(rows, bodies):
        text = (r["summary"] or "") + "\n" + body
        segs = (r["segments"] or "").split(",")
        seg = next((x for x in segs if x and x not in ("policy", "infra")), segs[0] if segs else "")
        con.execute("DELETE FROM prices WHERE article_id=?", (r["id"],))
        for pr in insights.extract_prices(r["title"] + ". " + text):
            provs = tagger._match_word(tagger.normalize(pr["snippet"]), tagger.PROVINCES) or (r["provinces"] or "").split(",")
            _insert_price(con, r["id"], pr, provs[0] if provs else "", seg)
        _save_rates(con, r["id"], r["title"], text)
        lg = insights.legal_info(r["title"], text, bool(r["official"]))
        con.execute("DELETE FROM legal WHERE article_id=?", (r["id"],))
        if lg:
            con.execute("INSERT INTO legal VALUES (?,?,?,?,?,?,?,?)",
                        (r["id"], lg["doc_type"], lg["doc_no"], lg["other_docs"], lg["topics"], lg["effective"],
                         lg["change"], int(lg["draft"])))
        devs = insights.developers(r["title"], (r["summary"] or "") + " " + body[:3000])
        types = set(filter(None, (r["types"] or "").split(",")))
        if devs:
            types.add("developers")
        if lg:
            types.add("legal")
        if con.execute("SELECT 1 FROM prices WHERE article_id=? LIMIT 1", (r["id"],)).fetchone():
            types.add("prices")
        con.execute("UPDATE articles SET types=? WHERE id=?", (",".join(sorted(types)), r["id"]))
        _save_facts(con, r["id"], trackers.extract(r["title"], text, r["provinces"] or ""))
        con.execute("UPDATE articles SET developers=?, events=?, analyzed=1 WHERE id=?",
                    (",".join(devs), ",".join(insights.developer_events(r["title"], r["summary"] or "")), r["id"]))
    con.commit()
    if own:
        con.close()
    print(f"  analysed {len(rows)} articles", flush=True)
    return len(rows)


def _download(src):
    """Network part of a fetch (runs in parallel). Returns (items, error)."""
    try:
        items = _items_for(src)
        if not items and src.get("type") == "html":
            # nothing new is fine, but zero links at all means the page layout changed
            if not scrape_listing(src["url"], _get(src["url"]), src["pattern"], bool(src.get("keep_query"))):
                raise ValueError("no article links found; the page layout may have changed")
        return items, None
    except Exception as e:  # keep going if one source fails
        return [], f"{type(e).__name__}: {e}"[:200]


def _block_links(page_url, raw, heading, pattern, n=10):
    """Links listed under a heading such as 'Đọc nhiều' (most read)."""
    text = raw.decode("utf-8", "replace")
    m = re.search(re.escape(heading), text, re.I)
    if not m:
        return []
    return scrape_listing(page_url, text[m.end(): m.end() + 30000].encode("utf-8"), pattern)[:n]


def fetch_mostread(con):
    """Record which articles sit in the papers' own most-read lists this hour."""
    lists = load_sources().get("most_read", [])
    hour = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")
    now = datetime.now(timezone.utc).isoformat()
    for ml in lists:
        if not ml.get("enabled", True):
            continue
        try:
            raw = _get(ml["url"])
            if ml["type"] == "rss":
                items = parse_feed(raw)[:ml.get("top", 20)]
            elif ml["type"] == "block":
                items = _block_links(ml["url"], raw, ml["heading"], ml["pattern"], ml.get("top", 10))
            else:
                items = scrape_listing(ml["url"], raw, ml["pattern"])[:ml.get("top", 20)]
            for rank, it in enumerate(items, 1):
                if it.get("published"):
                    it["published"] = _not_future(it["published"], now)
                con.execute("INSERT OR IGNORE INTO mostread VALUES (?,?,?,?,?)", (it["url"], ml["paper"], ml["name"], rank, hour))
                if not con.execute("SELECT 1 FROM articles WHERE url=?", (it["url"],)).fetchone():
                    t = tagger.tag(it["title"], it.get("summary", ""), it["url"])
                    cur = con.execute(
                        "INSERT OR IGNORE INTO articles (url,title,summary,source,lang,published,fetched,segments,signals,score,"
                        "provinces,promo,official,relevance,types) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)",
                        (it["url"], it["title"], it.get("summary", ""), ml["name"], "", it.get("published") or now, now,
                         ",".join(t["segments"]), ",".join(t["signals"]), t["score"], ",".join(t["provinces"]),
                         int(t["promo"]), t["relevance"], ",".join(t["types"])))
                    if cur.rowcount:
                        con.execute("UPDATE articles SET dup_of=? WHERE id=?",
                                    (_find_dup(con, cur.lastrowid, it["title"], it.get("published") or now), cur.lastrowid))
            if not items:
                raise ValueError("most-read list not found on the page; the layout may have changed")
            ok, msg = 1, f"ok ({len(items)} listed)"
        except Exception as e:
            ok, msg = 0, f"{type(e).__name__}: {e}"[:200]
        con.execute("INSERT OR REPLACE INTO source_status (url,name,last_run,ok,message,new_items) VALUES (?,?,?,?,?,?)",
                    (ml["url"], "Most read: " + ml["name"], now, ok, msg, 0))
        print(f"  {'OK ' if ok else 'ERR'} most read {ml['name']}: {msg}", flush=True)
    # the Reports tab looks back 30 days at most; keep 90 and drop older hourly snapshots
    con.execute("DELETE FROM mostread WHERE seen<?", (_since(MOSTREAD_KEEP_DAYS)[:13],))
    con.commit()


MOSTREAD_KEEP_DAYS = 90


def popular(days=7):
    """Most-read ranking (hours an article sat in a paper's most-read list) and most-covered ranking."""
    since = _since(days)
    since_hour = since[:13]
    con = db()
    reads = {}
    for r in con.execute(
            "SELECT a.id, a.dup_of, m.paper, COUNT(*) n, MIN(m.rank) best FROM mostread m JOIN articles a ON a.url=m.url "
            "WHERE m.seen>=? GROUP BY a.id, m.paper", (since_hour,)):
        key = r["dup_of"] or r["id"]
        d = reads.setdefault(key, {"papers": {}, "best": 99})
        d["papers"][r["paper"]] = d["papers"].get(r["paper"], 0) + r["n"]
        d["best"] = min(d["best"], r["best"])
    cover = {r[0]: r[1] for r in con.execute(
        "SELECT dup_of, COUNT(*)+1 FROM articles WHERE dup_of IS NOT NULL AND published>=? GROUP BY dup_of", (since,))}
    ids = set(reads) | {k for k, v in cover.items() if v >= 2}
    rows = {}
    if ids:
        for r in con.execute("SELECT id,title,url,source,published,provinces,types,relevance FROM articles WHERE id IN (%s)"
                             % ",".join("?" * len(ids)), list(ids)):
            d = dict(r)
            d["reads"] = reads.get(r["id"], {}).get("papers", {})
            d["best_rank"] = reads.get(r["id"], {}).get("best")
            d["coverage"] = cover.get(r["id"], 1)
            d["also"] = [dict(x) for x in con.execute("SELECT source,url FROM articles WHERE dup_of=?", (r["id"],))]
            rows[r["id"]] = d
    papers = sorted({m["paper"] for m in load_sources().get("most_read", [])})
    con.close()
    return {"days": days, "articles": list(rows.values()), "papers": papers}


def fetch_all():
    """Fetch every enabled source, store new articles. Returns a short report."""
    from concurrent.futures import ThreadPoolExecutor
    with _lock:
        cfg = load_sources()
        sources = [s for s in cfg["sources"] if s.get("enabled", True)]
        db().close()  # run any one-time database upgrade here, before the worker threads open the database
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_download, sources))
        con = db()
        now = datetime.now(timezone.utc).isoformat()
        report = []
        for src, (items, err) in zip(sources, results):
            new = 0
            for a in items:
                a["published"] = _not_future(a["published"], now)
                t = tagger.tag(a["title"], a["summary"], a["url"], src.get("re_section", False),
                               bool(src.get("official")), _home_provinces(src))
                cur = con.execute(
                    "INSERT OR IGNORE INTO articles (url,title,summary,source,lang,published,fetched,segments,signals,score,provinces,promo,official)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (a["url"], a["title"], a["summary"], src["name"], src.get("lang", ""),
                     a["published"] or now, now, ",".join(t["segments"]), ",".join(t["signals"]), t["score"],
                     ",".join(t["provinces"]), 0 if src.get("official") else int(t["promo"]),
                     1 if src.get("official") else 0),
                )
                if cur.rowcount:
                    dup = None if src.get("official") else _find_dup(con, cur.lastrowid, a["title"], a["published"] or now)
                    con.execute("UPDATE articles SET relevance=?, dup_of=?, types=? WHERE id=?",
                                (t["relevance"], dup, ",".join(t["types"]), cur.lastrowid))
                new += cur.rowcount
            ok, msg = (0, err) if err else (1, "ok")
            con.execute(
                "INSERT OR REPLACE INTO source_status (url,name,last_run,ok,message,new_items) VALUES (?,?,?,?,?,?)",
                (src["url"], src["name"], now, ok, msg, new),
            )
            report.append({"source": src["name"], "ok": bool(ok), "new": new, "message": msg})
            print(f"  {'OK ' if ok else 'ERR'} {src['name']}: {new} new" + ("" if ok else f" ({msg})"), flush=True)
        con.commit()
        try:
            fetch_mostread(con)
        except Exception as e:
            print("  most-read failed:", e)
        try:
            analyze_pending(con=con)
        except Exception as e:
            print("  analysis failed:", e)
        con.execute("PRAGMA optimize")  # keep SQLite's query planner statistics fresh
        con.close()
        return report


def _home_provinces(src):
    """Provinces a provincial government source covers ("province": "HCMC" or a list) in sources.json."""
    p = src.get("province") or []
    return [p] if isinstance(p, str) else list(p)


def _retag(con, only=None):
    cols = {r[1] for r in con.execute("PRAGMA table_info(articles)")}
    try:
        srcs = {x["name"]: x for x in load_sources()["sources"]}
    except Exception:
        srcs = {}
    for row in con.execute("SELECT * FROM articles").fetchall():
        if only is not None and row["id"] not in only:
            continue
        official = "official" in cols and row["official"]
        src = srcs.get(row["source"], {})
        t = tagger.tag(row["title"], row["summary"], row["url"], bool(src.get("re_section")), bool(official),
                       _home_provinces(src))
        con.execute("UPDATE articles SET segments=?, signals=?, score=?, provinces=?, promo=? WHERE id=?",
                    (",".join(t["segments"]), ",".join(t["signals"]), t["score"],
                     ",".join(t["provinces"]), 0 if official else int(t["promo"]), row["id"]))
        if "types" in cols:
            extra = set()
            if "developers" in cols and row["developers"]:
                extra.add("developers")
            con.execute("UPDATE articles SET types=? WHERE id=?", (",".join(sorted(set(t["types"]) | extra)), row["id"]))
        if "relevance" in cols:
            con.execute("UPDATE articles SET relevance=? WHERE id=?", (t["relevance"], row["id"]))
    con.commit()


DUP_WINDOW_DAYS = 4


def _find_dup(con, new_id, title, published, earlier_only=False):
    """Return the id of an earlier article that tells the same story, or None."""
    toks = tagger.title_tokens(title)
    if len(toks) < 5:
        return None
    try:
        t0 = datetime.fromisoformat(published)
    except Exception:
        t0 = datetime.now(timezone.utc)
    lo = (t0 - timedelta(days=DUP_WINDOW_DAYS)).isoformat()
    hi = published if earlier_only else (t0 + timedelta(days=DUP_WINDOW_DAYS)).isoformat()
    for r in con.execute("SELECT id,title,dup_of FROM articles WHERE official=0 AND id<>? AND published BETWEEN ? AND ?"
                         + (" AND (published<? OR id<?)" if earlier_only else "") + " ORDER BY published",
                         (new_id, lo, hi) + ((published, new_id) if earlier_only else ())):
        if tagger.same_story(toks, tagger.title_tokens(r["title"])):
            return r["dup_of"] or r["id"]
    return None


def _dedupe_all(con):
    con.execute("UPDATE articles SET dup_of=NULL")
    con.commit()
    for r in con.execute("SELECT id,title,published FROM articles WHERE official=0 ORDER BY published, id").fetchall():
        d = _find_dup(con, r["id"], r["title"], r["published"], earlier_only=True)
        if d:
            con.execute("UPDATE articles SET dup_of=? WHERE id=?", (d, r["id"]))
    con.commit()


def retag_all():
    """Re-apply tagging rules to every stored article (after editing tagger.py)."""
    con = db()
    _retag(con)
    _dedupe_all(con)
    con.close()


# ---------------------------------------------------------------- queries
def query_articles(params):
    q = params.get("q", "").strip()
    where, args = [], []
    for field, col in (("segment", "segments"), ("signal", "signals")):
        v = params.get(field, "")
        if v:
            where.append(f"(','||{col}||',') LIKE ?")
            args.append(f"%,{v},%")
    if params.get("type"):
        where.append("(','||types||',') LIKE ?")
        args.append(f"%,{params['type']},%")
    if params.get("province"):
        where.append("(','||provinces||',') LIKE ?")
        args.append(f"%,{params['province']},%")
    if params.get("region"):
        names = [p for p, r in tagger.REGION.items() if r == params["region"]]
        where.append("(" + " OR ".join("(','||provinces||',') LIKE ?" for _ in names) + ")")
        args += [f"%,{n},%" for n in names]
    rel = params.get("relevance", "re")
    if rel == "re":
        where.append("relevance IN ('core','related')")
    elif rel == "core":
        where.append("relevance = 'core'")
    if params.get("dups") != "show":
        where.append("dup_of IS NULL")
    if params.get("kind") == "official":
        where.append("official = 1")
    elif params.get("kind") == "news":
        where.append("official = 0")
    if params.get("promo") == "hide":
        where.append("promo = 0")
    elif params.get("promo") == "only":
        where.append("promo = 1")
    if params.get("source"):
        where.append("source = ?")
        args.append(params["source"])
    if params.get("starred") == "1":
        where.append("starred = 1")
    if params.get("noted") == "1":
        where.append("(COALESCE(note,'')<>'' OR COALESCE(tags,'')<>'')")
    if params.get("tag"):
        where.append("(','||tags||',') LIKE ?")
        args.append(f"%,{params['tag']},%")
    if params.get("ids"):
        ids = [int(x) for x in params["ids"].split(",") if x.isdigit()][:500]
        where.append("id IN (%s)" % (",".join("?" * len(ids)) or "NULL"))
        args += ids
    if params.get("days"):
        where.append("published >= ?")
        days = int(params["days"])
        args.append(datetime.fromtimestamp(time.time() - days * 86400, timezone.utc).isoformat())
    order = {"priority": "score DESC, published DESC", "date": "published DESC"}.get(
        params.get("sort"), "official DESC, score DESC, published DESC")  # default: official sources first
    sql = "SELECT * FROM articles" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order}"
    con = db()
    rows = [dict(r) for r in con.execute(sql, args).fetchall()]
    con.close()
    if q:
        terms = tagger.normalize(q).split()
        rows = [r for r in rows if all(t in tagger.normalize(r["title"] + " " + r["summary"] + " " + r["source"]) for t in terms)]
    total = len(rows)
    rows = rows[:min(int(params.get("limit", 500)), 5000)]
    ids = [r["id"] for r in rows]
    if ids:  # "also reported by" for each story
        con = db()
        also = {}
        for r in con.execute("SELECT dup_of, source, url FROM articles WHERE dup_of IN (%s)" % ",".join("?" * len(ids)), ids):
            also.setdefault(r["dup_of"], []).append({"source": r["source"], "url": r["url"]})
        con.close()
        for r in rows:
            r["also"] = also.get(r["id"], [])
    return {"total": total, "articles": rows}


def _since(days):
    return datetime.fromtimestamp(time.time() - float(days) * 86400, timezone.utc).isoformat()


def get_prices(days=180):
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT p.*, a.title, a.url, a.source, a.published, a.provinces FROM prices p JOIN articles a ON a.id=p.article_id "
        "WHERE a.published>=? ORDER BY a.published DESC", (_since(days),))]
    facts = [dict(r) for r in con.execute("SELECT article_id, kind, name FROM facts WHERE name<>''")]
    con.close()
    comps.annotate(rows, facts)
    for r in rows:
        del r["provinces"]
    return {"prices": rows}


def get_reviews():
    """Daniel's decisions on price comparables: {key: {status, project, asset, market, note, row}}."""
    con = db()
    out = {r["k"]: json.loads(r["data"]) for r in con.execute("SELECT k, data FROM comp_review")}
    con.close()
    return {"reviews": out}


def save_review(k, data):
    con = db()
    if data:
        con.execute("INSERT OR REPLACE INTO comp_review VALUES (?,?,?)",
                    (k, json.dumps(data, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
    else:
        con.execute("DELETE FROM comp_review WHERE k=?", (k,))
    con.commit()
    con.close()


def get_rates(days=365):
    """Bank rates read from articles, newest first. was / was_date = the previous reading of the same bank, product, term and conditions."""
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT r.*, a.title, a.url, a.source, a.published FROM rates r JOIN articles a ON a.id=r.article_id "
        "WHERE a.published>=? AND a.dup_of IS NULL ORDER BY a.published DESC, r.id", (_since(days),))]
    con.close()
    key = lambda r: (r["bank"], r["kind"], r["term"], r["cond"])
    # one article giving two rates for the same product (e.g. two deposit sizes) can't be compared with the next one
    count = {}
    for r in rows:
        count[key(r), r["article_id"]] = count.get((key(r), r["article_id"]), 0) + 1
    last = {}
    for r in reversed(rows):
        if r["bank"] == "Market" or r["rate_high"] or (r["kind"] == "deposit" and not r["term"]) or count[key(r), r["article_id"]] > 1:
            continue
        old = last.get(key(r))
        if old:
            r["was"], r["was_date"] = old["rate"], old["published"]
        last[key(r)] = r
    return {"rates": rows}


RATE_MOVE = 0.5  # percentage points that count as a big change in the daily report


def rate_moves(since):
    """Banks whose rate moved by RATE_MOVE or more, reported since the given time."""
    return [r for r in get_rates(90)["rates"] if r["published"] >= since and "was" in r and abs(r["rate"] - r["was"]) >= RATE_MOVE]


_LAND_RE = re.compile(r"bang gia (?:cac loai )?dat|he so (?:dieu chinh )?(?:muc )?(?:bien dong )?(?:thi truong )?(?:ve )?gia dat|he so dieu chinh (?:muc )?bien dong|he so k(?![a-z])|"
                      r"(?:giam|tang) \d+% gia dat")
_LAND_DRAFT = re.compile(r"du thao|de xuat|lay y kien|khao sat|sap (?:dieu chinh|thay doi)|xay dung|ke hoach|gop y|se duoc|gap rut|ra soat")


def get_land(days=400):
    """Land price tables and coefficients (K): hand-checked documents per province, plus what the news and gazettes say."""
    with open(os.path.join(HERE, "landprice.json"), encoding="utf-8") as f:
        base = json.load(f)
    con = db()
    items = []
    for r in con.execute(
            "SELECT a.id,a.title,a.summary,a.url,a.source,a.published,a.official,a.provinces,l.doc_type,l.doc_no FROM articles a "
            "LEFT JOIN legal l ON l.article_id=a.id WHERE a.published>=? AND a.relevance<>'off' AND a.dup_of IS NULL AND a.promo=0 "
            "ORDER BY a.published DESC", (_since(days),)):
        title = tagger.normalize(r["title"])
        if not _LAND_RE.search(title):
            continue
        # a province in the headline wins over places merely mentioned in the summary
        provs = tagger._match_word(title, tagger.PROVINCES) or [p for p in (r["provinces"] or "").split(",") if p]
        d = {k: r[k] for k in ("id", "title", "url", "source", "published", "official", "doc_type", "doc_no")}
        d["summary"] = (r["summary"] or "")[:300]
        d["provinces"] = ",".join(provs)
        d["about"] = "k" if re.search(r"he so", title) else "table"
        d["draft"] = int(bool(_LAND_DRAFT.search(title)) and not r["official"])
        items.append(d)
    con.close()
    return dict(base, items=items)


def get_legal(days=365):
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT l.*, a.id, a.title, a.url, a.source, a.published, a.official, a.provinces FROM legal l "
        "JOIN articles a ON a.id=l.article_id WHERE a.published>=? ORDER BY a.published DESC", (_since(days),))]
    con.close()
    return {"legal": rows}


def get_developers(days=180):
    con = db()
    rows = [dict(r) for r in con.execute(
        "SELECT id,title,url,source,published,developers,events,provinces,score,promo FROM articles "
        "WHERE developers<>'' AND dup_of IS NULL AND published>=? ORDER BY published DESC", (_since(days),))]
    con.close()
    return {"articles": rows, "watchlist": load_watchlist(), "all": list(insights.DEVELOPERS),
            "groups": {g: list(d) for g, d in insights.DEVELOPER_GROUPS.items()}, "default": insights.DEFAULT_WATCHLIST}


def get_trackers(days=365):
    con = db()
    rows = []
    for r in con.execute(
            "SELECT f.*, a.title, a.url, a.source, a.published, a.developers, a.official FROM facts f JOIN articles a ON a.id=f.article_id "
            "WHERE a.published>=? AND a.dup_of IS NULL ORDER BY a.published DESC", (_since(days),)):
        d = dict(r)
        d.update(json.loads(d.pop("data") or "{}"))
        rows.append(d)
    con.close()
    return {"facts": rows}


def digest(hours=24):
    """Top news for the period, by region of Daniel's priority provinces, plus legal, prices and watchlist."""
    since = _since(hours / 24)
    con = db()
    arts = [dict(r) for r in con.execute(
        "SELECT id,title,url,source,published,provinces,segments,signals,score,official,summary FROM articles "
        "WHERE published>=? AND relevance<>'off' AND dup_of IS NULL AND promo=0 ORDER BY score DESC, published DESC", (since,))]
    regions = {}
    for reg in ("North", "Central", "South"):
        names = [p for p, r in tagger.REGION.items() if r == reg]
        regions[reg] = [a for a in arts if not a["official"]
                        and any(n in (a["provinces"] or "").split(",") for n in names)][:8]
    national = [a for a in arts if not a["provinces"] and not a["official"]][:8]
    official = [a for a in arts if a["official"]][:12]  # already ranked by score: RE-relevant government items
    legal = [dict(r) for r in con.execute(
        "SELECT l.doc_type,l.doc_no,l.topics,l.effective,l.change,a.title,a.url,a.source FROM legal l JOIN articles a ON a.id=l.article_id "
        "WHERE a.published>=? ORDER BY a.published DESC LIMIT 12", (since,))]
    prices = [dict(r) for r in con.execute(
        "SELECT p.kind,p.value,p.value_high,p.label,p.province,a.title,a.url FROM prices p JOIN articles a ON a.id=p.article_id "
        "WHERE a.published>=? ORDER BY a.published DESC LIMIT 20", (since,))]
    wl = load_watchlist()
    dev = [dict(r) for r in con.execute(
        "SELECT title,url,source,developers,events FROM articles WHERE published>=? AND developers<>'' AND dup_of IS NULL "
        "ORDER BY score DESC LIMIT 60", (since,))]
    dev = [d for d in dev if set(d["developers"].split(",")) & set(wl)][:12]
    con.close()
    facts = [f for f in get_trackers(hours / 24 + 0.01)["facts"] if f["published"] >= since]
    trk = {}
    for f in facts:
        if f["kind"] == "project":
            continue
        k = (f["kind"], f.get("key") or f["snippet"][:40], f.get("stage"))
        if k not in trk:
            trk[k] = f
    return {"hours": hours, "since": since, "rate_moves": rate_moves(since), "official": official, "regions": regions, "national": national,
            "legal": legal, "prices": prices, "developers": dev, "trackers": list(trk.values())[:40],
            "count": len(arts)}


def digest_html(g, title):
    """The digest as a simple HTML email."""
    e = html.escape
    def li(a, extra=""):
        return f'<li style="margin:4px 0"><a href="{e(a["url"])}">{e(a["title"])}</a> <span style="color:#777">{e(a.get("source",""))}{extra}</span></li>'
    def block(h, items, f=li):
        body = "".join(f(a) for a in items) if items else '<li style="color:#777">Nothing new.</li>'
        return f'<h3 style="margin:18px 0 6px;font-size:15px">{h}</h3><ol style="padding-left:20px;margin:0">{body}</ol>'
    parts = [f'<div style="font-family:Arial,sans-serif;font-size:14px;max-width:720px"><h2 style="font-size:18px">{e(title)}</h2>']
    parts.append(block("🏛 Official: government sites and gazettes", g.get("official", []),
                       lambda a: li(a, f' · {e(a["provinces"])}' if a.get("provinces") else "")))
    parts.append(block("North: Hanoi, Hai Phong, Quang Ninh, Bac Ninh", g["regions"]["North"]))
    parts.append(block("Central: Da Nang, Quang Nam, Quang Ngai", g["regions"]["Central"]))
    parts.append(block("South: HCMC, Dong Nai, Binh Duong, Long An, Ba Ria Vung Tau", g["regions"]["South"]))
    parts.append(block("Nationwide market & policy", g["national"]))
    parts.append(block("Legal documents", g["legal"], lambda x: li(x, f' · <b>{e(x["doc_type"])} {e(x["doc_no"])}</b>' + (f' · effective {e(x["effective"])}' if x["effective"] else ""))))
    fmt = lambda v: f"{v:,.0f}" if v >= 100 else f"{v:,.3g}"
    parts.append(block("Prices reported", g["prices"], lambda p: f'<li><b>{fmt(p["value"])}{"–" + fmt(p["value_high"]) if p["value_high"] else ""} {e(p["label"])}</b> {e(p["kind"])}{", " + e(p["province"]) if p["province"] else ""}: <a href="{e(p["url"])}">{e(p["title"])}</a></li>'))
    parts.append(block("Your developers", g["developers"], lambda a: li(a, f' · <b>{e(a["developers"])}</b> {e(a["events"])}')))
    parts.append('<p style="color:#777;font-size:12px">Sent by your RE News Tracker. Full app: https://huyphucvn-re.github.io/re-news-tracker/</p></div>')
    return "".join(parts)


def email_digest(force_weekly=False):
    """Send the digest by Gmail (secrets GMAIL_USER, GMAIL_APP_PASSWORD, DIGEST_TO)."""
    import smtplib
    from email.mime.text import MIMEText
    user, pw, to = os.environ.get("GMAIL_USER"), os.environ.get("GMAIL_APP_PASSWORD"), os.environ.get("DIGEST_TO")
    if not (user and pw and to):
        print("email not set up (GMAIL_USER / GMAIL_APP_PASSWORD / DIGEST_TO missing); skipping")
        return
    today = datetime.now(VN_TZ)
    sends = [(24, f"Daily real estate digest, {today:%d/%m/%Y}")]
    if force_weekly or today.weekday() == 0:
        sends.append((168, f"Weekly real estate digest, week to {today:%d/%m/%Y}"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(user, pw)
        for hours, subject in sends:
            msg = MIMEText(digest_html(digest(hours), subject), "html", "utf-8")
            msg["Subject"], msg["From"], msg["To"] = subject, user, to
            smtp.sendmail(user, [x.strip() for x in to.split(",")], msg.as_string())
            print("sent:", subject)


def prices_csv():
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["published", "province", "segment", "type", "value", "value_high", "unit", "project", "property_type", "market", "check",
                "source", "title", "evidence", "url"])
    for p in get_prices(3650)["prices"]:
        w.writerow([p["published"][:10], p["province"], p["segment"], p["kind"], p["value"], p["value_high"] or "",
                    p["label"], p["project"], p["asset"], p["market"], p["issues"], p["source"], p["title"], p["snippet"], p["url"]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def stats():
    con = db()
    out = {
        "total": con.execute("SELECT COUNT(*) FROM articles").fetchone()[0],
        "segments": {}, "signals": {},
        "sources": [dict(r) for r in con.execute("SELECT * FROM source_status ORDER BY name").fetchall()],
        "source_names": [r[0] for r in con.execute("SELECT DISTINCT source FROM articles ORDER BY source")],
    }
    out["provinces"] = {}
    out["regions"] = tagger.REGION
    out["promo"] = con.execute("SELECT COUNT(*) FROM articles WHERE promo=1").fetchone()[0]
    out["official"] = con.execute("SELECT COUNT(*) FROM articles WHERE official=1").fetchone()[0]
    out["relevance"] = {r[0]: r[1] for r in con.execute("SELECT relevance, COUNT(*) FROM articles GROUP BY relevance")}
    out["types"] = {k: con.execute("SELECT COUNT(*) FROM articles WHERE relevance<>'off' AND dup_of IS NULL AND (','||types||',') LIKE ?",
                                   (f"%,{k},%",)).fetchone()[0] for k in tagger.TYPE_LABELS}
    out["type_labels"] = tagger.TYPE_LABELS
    out["dups"] = con.execute("SELECT COUNT(*) FROM articles WHERE dup_of IS NOT NULL").fetchone()[0]
    for field, rules in (("segments", tagger.SEGMENTS), ("signals", tagger.SIGNALS), ("provinces", tagger.PROVINCES)):
        for k in rules:
            out[field][k] = con.execute(
                f"SELECT COUNT(*) FROM articles WHERE relevance<>'off' AND dup_of IS NULL AND (','||{field}||',') LIKE ?",
                (f"%,{k},%",)).fetchone()[0]
    con.close()
    return out


def export_csv(path=None):
    path = path or os.path.join(HERE, "articles.csv")
    con = db()
    rows = con.execute("SELECT published,source,official,relevance,dup_of,title,provinces,segments,signals,promo,score,starred,note,url FROM articles ORDER BY published DESC").fetchall()
    con.close()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel shows Vietnamese correctly
        w = csv.writer(f)
        w.writerow(["published", "source", "official_source", "relevance", "duplicate_of_id", "title", "provinces", "segments", "signals", "promotional", "priority", "starred", "note", "url"])
        for r in rows:
            w.writerow(list(r))
    return path


# ---------------------------------------------------------------- web server
PAGE_JS = ("xlsx.js", "inputs.js", "desk.js", "tools.js")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/":
            with open(os.path.join(HERE, "static", "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
        elif u.path[1:] in PAGE_JS:
            with open(os.path.join(HERE, "static", u.path[1:]), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/articles":
            self._json(query_articles(params))
        elif u.path == "/api/stats":
            self._json(stats())
        elif u.path == "/api/sources":
            self._json(load_sources())
        elif u.path == "/api/prices":
            self._json(get_prices(params.get("days", 180)))
        elif u.path == "/api/prices.csv":
            body = prices_csv()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=prices.csv")
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/legal":
            self._json(get_legal(params.get("days", 365)))
        elif u.path == "/api/developers":
            self._json(get_developers(params.get("days", 180)))
        elif u.path == "/api/digest":
            self._json(digest(int(params.get("hours", 24))))
        elif u.path == "/api/trackers":
            self._json(get_trackers(params.get("days", 365)))
        elif u.path == "/api/comp":
            self._json(get_reviews())
        elif u.path == "/api/rates":
            self._json(get_rates(params.get("days", 365)))
        elif u.path == "/api/land":
            self._json(get_land())
        elif u.path == "/api/popular":
            self._json(popular(int(params.get("days", 7))))
        elif u.path == "/api/info":
            self._json({"phone_url": PHONE_URL})
        elif u.path == "/api/export.csv":
            p = export_csv()
            with open(p, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", "attachment; filename=articles.csv")
            self.end_headers()
            self.wfile.write(body)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/fetch":
            self._json({"report": fetch_all()})
        elif u.path == "/api/watchlist":
            save_watchlist(self._body().get("developers", []))
            self._json({"ok": True})
        elif u.path == "/api/comp":
            b = self._body()
            save_review(b["k"], b.get("data"))
            self._json({"ok": True})
        elif u.path == "/api/star":
            b = self._body()
            con = db()
            con.execute("UPDATE articles SET starred=?, note=COALESCE(?, note) WHERE id=?",
                        (1 if b.get("starred") else 0, b.get("note"), b["id"]))
            con.commit()
            con.close()
            self._json({"ok": True})
        elif u.path == "/api/note":
            b = self._body()
            tags = ",".join(t.strip() for t in (b.get("tags") or "").split(",") if t.strip())
            con = db()
            con.execute("UPDATE articles SET note=?, tags=? WHERE id=?", ((b.get("note") or "").strip(), tags, b["id"]))
            con.commit()
            con.close()
            self._json({"ok": True})
        elif u.path == "/api/sources":
            b = self._body()
            cfg = load_sources()
            if b.get("action") == "add" and b.get("url"):
                try:
                    d = detect_source(b["url"].strip())
                except Exception as e:
                    self._json({"error": f"{e}"[:200]}, 400)
                    return
                src = {"name": b.get("name") or urllib.parse.urlparse(d["url"]).netloc, "type": d["type"],
                       "url": d["url"], "checked": True, "enabled": True}
                if d["type"] == "html":
                    src["pattern"] = d["pattern"]
                if b.get("official"):
                    src["official"] = True
                cfg["sources"].append(src)
                save_sources(cfg)
                self._json({"added": src, "found": d["found"], "sample": d["sample"]})
                return
            elif b.get("action") == "toggle":
                for s in cfg["sources"]:
                    if s["url"] == b.get("url"):
                        s["enabled"] = not s.get("enabled", True)
            elif b.get("action") == "remove":
                cfg["sources"] = [s for s in cfg["sources"] if s["url"] != b.get("url")]
            save_sources(cfg)
            self._json(cfg)
        else:
            self._json({"error": "not found"}, 404)


SITE_DAYS = 60
SITE_OFF_DAYS = 14  # off-topic articles are hidden by default; the phone page keeps only the recent ones, to load faster


def _slim(rows, arts, fields=("title", "url", "source", "published", "developers", "official")):
    """Leave out what the phone page can take from the article list itself (site-shim.js puts it back), and empty values."""
    by_id = {a["id"]: a for a in arts}
    out = []
    for r in rows:
        a = by_id.get(r["article_id"], {})
        out.append({k: v for k, v in r.items() if v not in (None, "") and not (k in fields and k in a and a[k] == v)})
    return out


def build_site(out_dir=None):
    """Write a static copy of the app (for GitHub Pages): index.html + data.json."""
    out_dir = out_dir or os.path.join(HERE, "site")
    os.makedirs(out_dir, exist_ok=True)
    since = datetime.fromtimestamp(time.time() - SITE_DAYS * 86400, timezone.utc).isoformat()
    con = db()
    cols = "id,url,title,summary,source,published,fetched,segments,signals,score,provinces,promo,official,relevance,dup_of,types,developers"
    arts = [dict(r) for r in con.execute(f"SELECT {cols} FROM articles WHERE published>=? AND (relevance<>'off' OR published>=?) "
                                          "ORDER BY published DESC", (since, _since(SITE_OFF_DAYS)))]
    status = [dict(r) for r in con.execute("SELECT * FROM source_status ORDER BY name")]
    con.close()
    data = {"updated": datetime.now(timezone.utc).isoformat(), "articles": arts, "status": status,
            "prices": _slim(get_prices(180)["prices"], arts), "legal": get_legal(365)["legal"],
            "developers": get_developers(180), "digest": {"24": digest(24), "168": digest(168)},
            "popular": {"7": popular(7), "30": popular(30)}, "type_labels": tagger.TYPE_LABELS,
            "trackers": _slim(get_trackers(365)["facts"], arts), "rates": get_rates(365)["rates"], "land": get_land(),
            "sources": load_sources()["sources"], "regions": tagger.REGION,
            "keys": {"segments": list(tagger.SEGMENTS), "signals": list(tagger.SIGNALS) + ["legal_doc"]}}
    with open(os.path.join(out_dir, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(HERE, "static", "index.html"), encoding="utf-8") as f:
        page = f.read()
    with open(os.path.join(HERE, "static", "site-shim.js"), encoding="utf-8") as f:
        shim = f.read()
    page = page.replace("<script>", "<script>\n" + shim + "\n</script>\n<script>", 1)
    page = page.replace('<a href="/api/export.csv">', '<a href="data.json" download>')
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    import shutil
    for js in PAGE_JS:
        shutil.copy(os.path.join(HERE, "static", js), os.path.join(out_dir, js))
    print(f"site written to {out_dir} ({len(arts)} articles)")


def _auto_refresh():
    while True:
        time.sleep(REFRESH_MINUTES * 60)
        try:
            fetch_all()
        except Exception as e:
            print("auto refresh failed:", e)


def _lan_ip():
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "your-computer-ip"
    finally:
        s.close()


def serve(open_browser=True, phone=False, fetch_first=False):
    threading.Thread(target=_auto_refresh, daemon=True).start()
    if fetch_first:
        threading.Thread(target=fetch_all, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0" if phone else "127.0.0.1", PORT), Handler)
    url = f"http://localhost:{PORT}"
    print(f"News tracker running at {url}  (Ctrl+C to stop)")
    if phone:
        global PHONE_URL
        PHONE_URL = f"http://{_lan_ip()}:{PORT}"
        print(f"On your phone (same Wi-Fi): {PHONE_URL}")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def merge_db(path, label):
    """Copy articles (with their prices, legal details, facts and most-read history) that are in another copy
    of the database but missing here. All or nothing, and done once per label."""
    con = db()
    if con.execute("SELECT 1 FROM meta WHERE k=?", ("merged_" + label,)).fetchone():
        print(f"  {label}: already merged")
        return 0
    con.execute("ATTACH ? AS old", (path,))
    have = {r[0] for r in con.execute("SELECT name FROM old.sqlite_master WHERE type='table'")}
    cols = [r[1] for r in con.execute("PRAGMA main.table_info(articles)") if r[1] != "id"]
    names = ",".join(cols)
    with con:  # one transaction: rolls back on any error
        first_new = con.execute("SELECT COALESCE(MAX(id),0) FROM main.articles").fetchone()[0]
        added = con.execute(f"INSERT INTO main.articles ({names}) SELECT {names} FROM old.articles o "
                            "WHERE NOT EXISTS (SELECT 1 FROM main.articles m WHERE m.url=o.url)").rowcount
        con.execute("CREATE TEMP TABLE idmap AS SELECT o.id AS old_id, m.id AS new_id, m.id>? AS added "
                    "FROM old.articles o JOIN main.articles m ON m.url=o.url", (first_new,))
        con.execute("CREATE INDEX temp.idmap_old ON idmap(old_id)")
        # dup_of holds an article id, and ids differ between the two databases
        con.execute("UPDATE main.articles SET dup_of=(SELECT new_id FROM idmap WHERE old_id=main.articles.dup_of) "
                    "WHERE id>? AND dup_of IS NOT NULL", (first_new,))
        for table in ("prices", "legal", "facts", "rates"):
            if table not in have:  # a backup from an older version
                continue
            tc = [r[1] for r in con.execute(f"PRAGMA main.table_info({table})") if r[1] not in ("id", "article_id")]
            con.execute(f"INSERT INTO main.{table} (article_id,{','.join(tc)}) SELECT i.new_id,{','.join('t.' + c for c in tc)} "
                        f"FROM old.{table} t JOIN idmap i ON i.old_id=t.article_id WHERE i.added")
        con.execute("INSERT OR IGNORE INTO main.mostread SELECT * FROM old.mostread")
        # a restored article may point to one that has since become a copy itself: point to the first report
        con.execute("UPDATE articles SET dup_of=(SELECT l.dup_of FROM articles l WHERE l.id=articles.dup_of) "
                    "WHERE dup_of IN (SELECT id FROM articles WHERE dup_of IS NOT NULL)")
        con.execute("DELETE FROM meta WHERE k IN ('rates_rules', 'price_decimals', 'fix_dec27')")  # run these upgrades on the restored rows too
        con.execute("INSERT INTO meta VALUES (?,?)", ("merged_" + label, datetime.now(timezone.utc).isoformat()))
    con.close()
    print(f"  {label}: {added} articles restored")
    return added


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "fetch":
        fetch_all()
    elif cmd == "serve":
        serve()
    elif cmd == "background":  # used by start-at-login: no browser window, phone access on
        serve(open_browser=False, phone=True, fetch_first=True)
    elif cmd == "phone":
        serve(phone=True, fetch_first=True)
    elif cmd == "export":
        print(export_csv())
    elif cmd == "email-digest":
        email_digest(force_weekly="--weekly" in sys.argv)
    elif cmd == "build-site":
        build_site()
    elif cmd == "analyze":  # read full text of older articles (backfill)
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 400
        analyze_pending(limit=n)
    elif cmd == "retag":
        retag_all()
    elif cmd == "merge-db":  # merge-db <file> <label>: bring back articles from a backup
        merge_db(sys.argv[2], sys.argv[3])
    else:
        print("Fetching feeds...")
        fetch_all()
        serve()
