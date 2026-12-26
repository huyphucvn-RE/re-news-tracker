"""Price comparables for a financial model, built on the prices read by insights.extract_prices.

annotate(rows, facts) adds to every price row:
- project / project_from  the project the price belongs to, and where the name was read (sentence, headline, article)
- asset    apartment, townhouse / villa, land plot, office, retail, industrial, social housing
- market   primary (developer's price) or secondary (resale)
- basis    project | average (an area or market average) | other
- issues   why a row should be checked before use; empty = ready to use
- grp      id of the row that leads a group of repeat reports of the same price

Rule based. Nothing is dropped: a doubtful price is labelled, and Daniel approves or rejects each one.
"""
import math
import re

import insights
import tagger
import trackers


def _rx(*words):
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])")


_ASSETS = [  # first match wins; tested on the sentence, then on the headline
    ("Social housing", _rx("nha o xa hoi", "noxh", "social housing")),
    ("Industrial", _rx("khu cong nghiep", "cum cong nghiep", "dat cong nghiep", "nha xuong", "nha kho", "kho bai", "kcn", "warehouse", "industrial")),
    ("Office", _rx("van phong", "office")),
    ("Townhouse / villa", _rx("biet thu", "nha pho", "lien ke", "shophouse", "thap tang", "nha lien tho", "nha mat pho", "villas?", "townhouses?", "nha rieng")),
    ("Apartment", _rx("can ho", "chung cu", "studio", "phong ngu", "cao tang", "penthouse", "apartments?", "condominiums?")),
    ("Retail", _rx("mat bang ban le", "ban le", "trung tam thuong mai", "retail")),
    ("Land plot", _rx("dat nen", "lo dat", "thua dat", "khu dat", "dat o", "nen dat", "dat nong nghiep", "gia dat", "land plots?")),
]
_SECONDARY = _rx("thu cap", "chuyen nhuong", "ban lai", "rao ban", "gia rao", "sang tay", "rao", "cat lo", "secondary", "resale", "tin dang")
_PRIMARY = _rx("so cap", "mo ban", "chu dau tu", "gia ban du kien", "ra mat", "chao ban", "primary", "dot ban hang", "ra hang")
_AVERAGE = _rx("trung binh", "binh quan", "mat bang gia", "pho bien", "average", "phan khuc", "du an moi", "toan thi truong", "nhieu du an",
               "cac du an", "nguon cung", "khu vuc", r"thi truong")
_TABLE = _rx("bang gia dat", "theo bang gia", "bang gia 20\\d\\d", "vi tri 1", "he so dieu chinh", "hdnd", "gia dat cu the", "truoc dieu chinh", "sau dieu chinh", "dat o do thi", "dat o nong thon", "dat trong lua")
_NOT_PRICE = _rx("xay tron goi", "don gia xay", "chi phi xay", "suat dau tu", "suat von", "buoc gia", "phi quan ly", "phi bao tri", "kinh phi bao tri",
                 "tien coc", "dat coc", "chi phi hoan thien", "chi phi cai tao", "thu nhap", "boi thuong", "ho tro", "tien su dung dat", "loi nhuan",
                 "chenh lech", "construction cost")
_PAST = _rx("gia goc", "tung duoc", "truoc do", "truoc day", "ban dau", "tung tu choi", "cung ky", "thoi diem do", "luc mo ban", "khi mo ban")
_COMPARE = _rx("gan khu vuc", "so voi", "gan do la", "muc binh quan", "noi can ho", "noi gia")
_CHANGE = re.compile(r"(?:tang|giam|cong|tru|them|re hon|cao hon|thap hon|chenh)\s+(?:them\s+|khoang\s+|toi\s+|gan\s+|hon\s+)*$")
_YEAR = re.compile(r"(?<!\d)(20[012]\d)(?!\d)")
_BAD_NAME = re.compile(r"^(?:trung|chung|giao|valley|metro|noxh|qlda|citi|apec|management board|vinhomes|central park|thap|du an|lo|nam|bac|dong|tay|co|"
                       r"hello kitty|cua|theo|la|tai|cao cap|hang sang|can ho|nha o|moi|nay|tren|thap tang|cao tang)$")
_PREFIX = re.compile(r"^(?:kdt|kdc|chung cu|du an|khu do thi|khu dan cu)\s+")

# provinces and cities outside the priority list (new and old names)
_OTHER_PLACES = _rx("phu tho", "vinh phuc", "hoa binh", "thai nguyen", "bac kan", "lang son", "cao bang", "ha giang", "tuyen quang", "lao cai", "yen bai", "lai chau",
                    "dien bien", "son la", "ninh binh", "nam dinh", "ha nam", "hung yen", "thai binh", "thanh hoa", "nghe an", "ha tinh", "quang binh", "quang tri", "hue",
                    "binh dinh", "quy nhon", "gia lai", "kon tum", "dak lak", "dak nong", "phu yen", "khanh hoa", "nha trang", "ninh thuan", "binh thuan", "phan thiet", "lam dong",
                    "da lat", "binh phuoc", "tien giang", "ben tre", "tra vinh", "vinh long", "dong thap", "an giang", "phu quoc", "kien giang", "can tho", "hau giang",
                    "soc trang", "bac lieu", "ca mau", "singapore", "bangkok", "hong kong", "trung quoc", "thai lan")

# prices that can be a comparable; compensation and official land price tables have their own place (Land prices tab)
COMP_KINDS = {"selling price", "social housing price", "price (unclassified)", "auction", "rent", "industrial rent"}


def name_key(name):
    return _PREFIX.sub("", trackers.key(name))


def _good_name(name):
    k = name_key(name)
    return len(k) >= 4 and not _BAD_NAME.match(k) and not re.fullmatch(r"[\d\s]+", k) and not re.search(r"\b(?:lng|lrt|qcvn|noxh|khu cong nghiep)\b", k) and not (name.isupper() and len(name.split()) > 1 and re.search(r"[À-ỹ]", name))


def known_names(facts):
    """Names seen as a project in at least two articles, two words or more, by key. Finds 'The Matrix One' without 'dự án' before it."""
    seen, label = {}, {}
    for f in facts:
        n = f.get("name") or ""
        if f.get("kind") not in ("project", "supply", "approval", "deal") or not n or not _good_name(n) or trackers._is_place(n):
            continue
        k = name_key(n)
        # a plain place ("Thăng Long", "Mỹ Thuận") is not enough on its own: ask for a Latin-only word such as City, One, Tower
        if len(k.split()) < 2 or not any(re.fullmatch(r"[A-Za-z&-]{3,}", w) and w.lower() not in _VN_PLAIN for w in n.split()):
            continue
        seen.setdefault(k, set()).add(f["article_id"])
        label.setdefault(k, n)
    return {k: label[k] for k, a in seen.items() if len(a) >= 2}


_VN_PLAIN = {"nam", "long", "trung", "minh", "thanh", "linh", "sinh", "nha", "trang", "tho", "xuan", "hai", "tan", "cai", "lai", "anh", "hoa", "tien",
             "binh", "phong", "giang", "khu", "cung", "kdt", "kdc", "chung", "lang", "sang", "vinh", "quang", "tam", "hinh", "dinh", "kinh", "nghi", "bay"}


def _find_known(text, known):
    words = trackers.key(text).split()
    for n in range(min(6, len(words)), 1, -1):
        for i in range(len(words) - n + 1):
            k = " ".join(words[i:i + n])
            if k in known:
                return known[k]
    return ""


def _name_in(text, known, near=None):
    names = [(n, p) for n, p in trackers.project_names(trackers._nfc(text)) if _good_name(n)]
    if names:
        if near is not None:  # the last project named before the price
            before = [x for x in names if x[1] < near]
            return (before[-1] if before else names[0])[0]
        return names[0][0] if len({name_key(n) for n, _ in names}) == 1 else ""
    return _find_known(text, known)


def _first(rules, *texts):
    for t in texts:
        for label, rx in rules:
            if rx.search(t):
                return label
    return ""


def _price_pos(r):
    """Where the price sits in its sentence (the first number that equals the value)."""
    for m in re.finditer(r"\d[\d.]*(?:,\d+)?", r["snippet"]):
        try:
            v = trackers._num(m.group(0).rstrip("."))
        except ValueError:
            continue
        if any(abs(v * f - r["value"]) < 1e-6 * max(1, r["value"]) + 1e-9 for f in (1, 1000, 1e-3, 1e-6)):
            return m.start()
    return 0


def _mid(r):
    return (r["value"] + r["value_high"]) / 2 if r["value_high"] else r["value"]


def _median(a):
    s = sorted(a)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def annotate(rows, facts):
    known = known_names(facts)
    by_art = {}
    for f in facts:
        if f.get("name") and f.get("kind") in ("project", "supply") and _good_name(f["name"]):
            by_art.setdefault(f["article_id"], {}).setdefault(name_key(f["name"]), f["name"])
    for r in rows:
        pos = _price_pos(r)
        sent, title = tagger.normalize(r["snippet"]), tagger.normalize(r["title"])
        before = tagger.normalize(r["snippet"][:pos])
        kind = r["kind"]
        r["asset"] = _first(_ASSETS, before[-90:], sent)
        if kind in ("selling price", "price (unclassified)") and _TABLE.search(sent):
            kind = "land price"
        if kind == "social housing price" or (r["asset"] == "Social housing" and kind in ("selling price", "price (unclassified)")):
            kind, r["asset"] = "social housing price", "Social housing"
        r["ckind"] = kind
        r["comp"] = int(kind in COMP_KINDS)
        r["market"] = "primary" if _PRIMARY.search(sent) else "secondary" if _SECONDARY.search(sent) else ""
        if _PRIMARY.search(sent) and _SECONDARY.search(sent):  # both words: the one closest before the price
            p = max([m.end() for m in _PRIMARY.finditer(before)], default=-1)
            s = max([m.end() for m in _SECONDARY.finditer(before)], default=-1)
            r["market"] = "secondary" if s > p else "primary" if p > s else ""
        name, src = _name_in(r["snippet"], known, pos), "sentence"
        if not name:
            name, src = _name_in(r["title"], known), "headline"
        if not name and len(by_art.get(r["article_id"], {})) == 1:
            name, src = next(iter(by_art[r["article_id"]].values())), "article"
        average = bool(_AVERAGE.search(sent))
        if name and src != "sentence" and average:  # "giá trung bình tại Hà Nội" in an article about one project
            name = ""
        if kind == "land price" and _TABLE.search(sent):
            name = ""
        r["project"], r["project_from"] = name, src if name else ""
        r["basis"] = "project" if name else "average" if average else "other"
        issues = []
        if kind not in ("compensation",) and _NOT_PRICE.search(before[-70:]):
            issues.append("may not be a sale or rent price")
        if _CHANGE.search(before.rstrip() + " "):
            issues.append("may be a change, not a level")
        years = [int(y) for y in _YEAR.findall(r["snippet"])]
        if years and max(years) < int(r["published"][:4]):
            issues.append(f"figure from {max(years)}")
        if _PAST.search(before[-60:]):
            issues.append("may be a past price")
        if name and _COMPARE.search(before[-80:]):
            issues.append("may be the price of a neighbour or an average, not this project")
        if name and src != "sentence":
            issues.append(f"project name read from the {src}, not the sentence")
        elif name:
            at = tagger.normalize(r["snippet"]).find(name_key(name))
            between = r["snippet"][max(at, 0):pos]
            if insights._PRICE_RE.search(between):
                issues.append("several prices in the sentence, check which project")
        here = tagger._match_word(sent, tagger.PROVINCES)
        if len(here) == 1:  # the sentence is a better guide than the article's first province
            r["province"] = here[0]
        elsewhere = _OTHER_PLACES.search(sent)
        if elsewhere:
            issues.append("the sentence names a place outside your priority provinces")
        elif len(here) > 1:
            issues.append("the sentence names several provinces")
        elif not r["province"]:
            issues.append("no province")
        elif not here and "," in (r.get("provinces") or ""):
            issues.append("article covers several provinces")
        if kind == "price (unclassified)":
            issues.append("price type unclear")
        r["_i"] = issues
    # property type not in the sentence: use what other sentences say about the same project, then the headline
    seen = {}
    for r in rows:
        if r["project"] and r["asset"]:
            seen.setdefault(name_key(r["project"]), []).append(r["asset"])
    for r in rows:
        if r["asset"]:
            continue
        same = seen.get(name_key(r["project"]), []) if r["project"] else []
        r["asset"] = max(set(same), key=same.count) if same else _first(_ASSETS, tagger.normalize(r["title"]))
        if not same:
            r["_i"].append("property type read from the headline" if r["asset"] else "property type unclear")
    where = {}
    for r in rows:
        if r["project"] and r["province"]:
            where.setdefault(name_key(r["project"]), set()).add(r["province"])
    for r in rows:
        if r["project"] and len(where.get(name_key(r["project"]), ())) > 1:
            r["_i"].append("articles place this project in different provinces")
    # unusual level against similar prices (robust z-score on the log scale)
    fam = {}
    for r in rows:
        fam.setdefault((r["ckind"], r["asset"], r["currency"], r["unit"], r["per"]), []).append(r)
    for (_, asset, cur, unit, per), g in fam.items():
        logs = [math.log(_mid(r)) for r in g if _mid(r) > 0]
        med = _median(logs) if logs else 0
        mad = max(_median([abs(x - med) for x in logs]) if logs else 0, 0.25)
        for r in g:
            v = _mid(r)
            odd = len(logs) >= 8 and v > 0 and abs(math.log(v) - med) / (1.4826 * mad) > 3
            if cur == "VND" and unit == "m2" and not per and asset in ("Apartment", "Social housing") and not 8 <= v <= 800:
                odd = True
            if odd:
                r["_i"].append("unusual level against similar prices")
    # repeat reports: same price for the same project (or the same sentence) within 60 days
    lead = {}
    for r in sorted(rows, key=lambda r: (r["published"], r["id"])):
        who = name_key(r["project"]) if r["project"] else trackers.key(r["snippet"])[:80]
        k = (who, r["value"], r["value_high"], r["currency"], r["unit"], r["per"])
        t = r["published"][:10]
        if k in lead and _days(lead[k][1], t) <= 60:
            r["grp"] = lead[k][0]
            lead[k] = (lead[k][0], t)
        else:
            r["grp"] = r["id"]
            lead[k] = (r["id"], t)
        r["issues"] = "; ".join(r.pop("_i"))
    return rows


def _days(a, b):
    from datetime import date
    return abs((date.fromisoformat(b) - date.fromisoformat(a)).days)
