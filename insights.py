"""Analyst functions on top of the article store (rule based, no AI key needed).

- extract_prices: selling prices, rents, land prices, compensation and auction prices
- legal_info:     legal document number, type, topic, effective date, what changes
- developers / developer_events: which developers an article is about, and what kind of news
- article_text:   readable paragraphs of an article page (to find numbers beyond the summary)
"""
import html
import re
import unicodedata

import tagger

# ------------------------------------------------------------------ article text
_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)


def article_text(raw: bytes, limit=12000) -> str:
    text = raw.decode("utf-8", "replace")
    text = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", text, flags=re.S | re.I)
    paras = []
    for p in _P_RE.findall(text):
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", p))).strip()
        if len(t) >= 40:
            paras.append(t)
    return "\n".join(paras)[:limit]


def sentences(text: str):
    for s in re.split(r"(?<=[.!?;])\s+|\n+", text or ""):
        s = s.strip(" |")
        if 15 <= len(s) <= 600:
            yield s


# ------------------------------------------------------------------ prices
# Vietnamese numbers: "." groups thousands, "," is the decimal mark ("14,89" = 14.89; "282.000" = 282000).
# Some papers also write "20.47" with a decimal point: one or two digits after it can't be a thousands group.
_NUM = r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d+(?:,\d+|\.\d{1,2}(?!\d))?)"
_RANGE = _NUM + r"(?:\s*(?:-|–|đến|tới)\s*" + _NUM + r")?"
_PRICE_RE = re.compile(
    _RANGE + r"\s*(triệu|tr|tỷ|nghìn|ngàn|đồng|usd|đô la mỹ|\$)\s*(?:đồng|vnđ|vnd)?\s*"
    r"(?:/|mỗi|một|cho mỗi)\s*(m2|m²|mét vuông|căn hộ|căn|sản phẩm|lô)"
    r"(?:\s*(?:/|mỗi|một)\s*(tháng|năm|chu kỳ|kỳ))?",
    re.I,
)


def _num(s):
    if s is None:
        return None
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        return float(s.replace(".", ""))
    return float(s.replace(",", "."))


_RETAIL_OFFICE = re.compile(r"ban le|retail|mat pho|tren pho|tai pho|van phong|office")
_KIND_RULES = [
    ("compensation", ["boi thuong", "den bu", "tai dinh cu", "ho tro di doi"]),
    ("auction", ["dau gia", "khoi diem", "trung dau gia", "auction"]),
    ("land price", ["bang gia dat", "gia dat", "he so dieu chinh", "land price", "tien su dung dat"]),
    ("industrial rent", ["khu cong nghiep", "nha xuong", "nha kho", "kho bai", "kho xuong", " kho ", "industrial", "warehouse", "kcn"]),
    ("rent", ["thue", "rent", "lease", "cho thue"]),
    ("social housing price", ["nha o xa hoi", "social housing", "nha o cong nhan"]),
    ("selling price", ["gia ban", "mo ban", "can ho", "chung cu", "biet thu", "nha pho", "lien ke", "giao dich", "rao ban", "gia"]),
]


def _kind(before: str, after: str, per_period: bool, currency: str) -> str:
    # words just before the number decide first ("giá bán 14,9 triệu/m2, giá thuê ..." is a selling price)
    for context_norm in (before[-60:], before, after):
        for kind, words in _KIND_RULES:
            if any(w in context_norm for w in words):
                if kind == "industrial rent" and _RETAIL_OFFICE.search(before) and not re.search(r"cong nghiep|nha xuong|industrial", before[-60:]):
                    continue  # shop or office rent in an article that also covers warehouses
                if kind in ("rent", "industrial rent") and not per_period and "gia thue" not in before[-40:] \
                        and "rent" not in before[-40:]:
                    continue  # "mua, thuê nhà ở xã hội, giá 14,9 triệu/m2" is a selling price
                if kind in ("rent", "industrial rent") or not per_period:
                    return kind
    if per_period:
        return "rent"
    return "price (unclassified)"


def extract_prices(text: str):
    """Return a list of price observations found in text."""
    out, seen = [], set()
    for sent in sentences(text):
        for m in _PRICE_RE.finditer(sent):
            lo, hi = _num(m.group(1)), _num(m.group(2))
            mult_word = m.group(3).lower()
            per_obj = m.group(4).lower()
            period = (m.group(5) or "").lower()
            if lo is None:
                continue
            if mult_word in ("usd", "đô la mỹ", "$"):
                currency, factor = "USD", 1.0
            else:
                currency = "VND"
                # normalise VND to million VND
                factor = {"triệu": 1, "tr": 1, "tỷ": 1000, "nghìn": 0.001, "ngàn": 0.001, "đồng": 1e-6}[mult_word]
            unit = "m2" if per_obj in ("m2", "m²", "mét vuông") else "unit"
            per = {"tháng": "month", "năm": "year", "chu kỳ": "lease term", "kỳ": "lease term"}.get(period, "")
            before = tagger.normalize(sent[: m.start()][-120:])
            after = tagger.normalize(sent[m.end(): m.end() + 40])
            kind = _kind(before, after, bool(per), currency)
            if kind == "rent":  # warehouses named earlier in a long sentence
                lead = tagger.normalize(sent[: m.start()])
                if re.search(r"nha xuong|nha kho|kho xay san|dat cong nghiep", lead) and not _RETAIL_OFFICE.search(lead):
                    kind = "industrial rent"
            v_lo, v_hi = round(lo * factor, 4), (round(hi * factor, 4) if hi else None)
            # sanity limits (million VND per m2 or per unit; USD per m2)
            if currency == "VND" and unit == "m2" and not per and not (0.05 <= v_lo <= 2000):
                continue
            key = (kind, v_lo, v_hi, currency, unit, per)
            if key in seen:
                continue
            seen.add(key)
            out.append({
                "kind": kind, "value": v_lo, "value_high": v_hi, "currency": currency,
                "unit": unit, "per": per,
                "label": ("million VND" if currency == "VND" else "USD") + "/" + unit + (f"/{per}" if per else ""),
                "snippet": sent[:400],
            })
    return out


# ------------------------------------------------------------------ legal documents
_DOC_RE = re.compile(
    r"(Luật|Bộ luật|Nghị định|Thông tư liên tịch|Thông tư|Quyết định|Nghị quyết|Chỉ thị|Công văn|Văn bản hợp nhất)"
    r"\s*(?:số\s*)?(\d+\s?/\s?\d{4}\s?/\s?[A-ZĐa-zđ0-9\-]+|\d+/[A-ZĐ][A-ZĐ0-9\-]+|\d+/\d{4}/QH\d+)?",
)
_LAW_RE = re.compile(r"Luật\s+(Đất đai|Nhà ở|Kinh doanh bất động sản|Xây dựng|Quy hoạch đô thị và nông thôn|Quy hoạch|Đầu tư|Đầu tư công|Thuế[^,.;]{0,30})", re.I)
LEGAL_TOPICS = {
    "Land price": ["bang gia dat", "gia dat", "he so dieu chinh gia dat", "dinh gia dat", "land price"],
    "LURF / land rent": ["tien su dung dat", "tien thue dat", "thu tien su dung dat", "land use fee", "land rent"],
    "Compensation & resettlement": ["boi thuong", "tai dinh cu", "thu hoi dat", "giai phong mat bang", "compensation"],
    "Planning": ["quy hoach", "1/2000", "1/500", "phan khu", "zoning", "master plan"],
    "Housing": ["nha o", "nha o xa hoi", "chung cu", "housing"],
    "Real estate business": ["kinh doanh bat dong san", "real estate business", "du an bat dong san", "chuyen nhuong du an"],
    "Land law & land use": ["dat dai", "su dung dat", "chuyen muc dich", "giao dat", "cho thue dat", "land law"],
    "Investment procedure": ["chu truong dau tu", "chap thuan nha dau tu", "luat dau tu", "investment policy"],
    "Construction permits": ["giay phep xay dung", "cap phep xay dung", "building permit"],
}
_CHANGE_RE = re.compile(r"(quy định|sửa đổi|bổ sung|điều chỉnh|bãi bỏ|thay thế|có hiệu lực|ban hành|áp dụng|tăng|giảm|bắt buộc)", re.I)
_EFFECTIVE_RE = re.compile(r"(?:có hiệu lực|hiệu lực thi hành|áp dụng)\s*(?:thi hành\s*)?(?:từ|kể từ)?\s*(?:ngày\s*)?(\d{1,2}/\d{1,2}/\d{4}|\d{1,2}/\d{1,2})", re.I)


def legal_info(title: str, text: str, official: bool):
    """Return legal document details if the article is about a property-related legal document."""
    full = f"{title}. {text or ''}"
    docs = []
    for m in _DOC_RE.finditer(full):
        if m.group(2):
            docs.append((m.group(1), m.group(2)))
    for m in _LAW_RE.finditer(full):
        docs.append(("Luật", m.group(1).strip()))
    # for official documents the title is the document's own description, so match topics there only
    norm = tagger._clean(tagger.normalize(title if official else full))
    topics = [t for t, words in LEGAL_TOPICS.items() if any(w in norm for w in words)]
    is_legal = official or bool(docs) or re.search(r"(?<![a-z])(du thao|nghi dinh|thong tu|luat|quyet dinh|nghi quyet)(?![a-z])", tagger.normalize(title))
    if not is_legal or not topics:
        return None
    m = _DOC_RE.search(title)
    doc_type = (docs[0][0] if docs else (m.group(1) if m else ("Dự thảo" if "du thao" in tagger.normalize(title) else "")))
    eff = _EFFECTIVE_RE.search(full)
    change = ""
    for s in sentences(text or ""):
        if _CHANGE_RE.search(s) and s.strip() != title.strip():
            change = s
            break
    if not change:
        change = next(iter(sentences(text or "")), "")
    return {
        "doc_type": doc_type, "doc_no": docs[0][1] if docs else "",
        "other_docs": ", ".join(f"{a} {b}" for a, b in docs[1:4]),
        "topics": ",".join(topics), "effective": eff.group(1) if eff else "",
        "change": change[:500], "draft": "du thao" in tagger.normalize(title),
    }


# ------------------------------------------------------------------ developers
# name -> words that identify it, grouped as shown in the Developers drop-down. A word in small letters is matched
# without accents ("khang dien"). A word with capitals is matched exactly as written (or all in capitals), for names
# that are also ordinary words: "dự án giá rẻ" without accents reads "an gia", and "dig" is an English word.
# Keep a name unchanged once published: saved watchlists refer to it. Raise DEVELOPER_RULES after changing the list.
DEVELOPER_RULES = 1
DEVELOPER_GROUPS = {
    "Nationwide": {
        "Vinhomes / Vingroup": ["vinhomes", "vingroup", "vin group"],
        "Masterise": ["masterise", "masteri"],
        "Sun Group": ["sun group", "sungroup", "sun property", "sun hospitality group"],
        "Novaland": ["novaland", "nvl"],
        "Nam Long": ["nam long", "nlg"],
        "Khang Điền": ["khang dien", "kdh"],
        "Đất Xanh": ["Đất Xanh", "DXG", "DXS", "datxanh", "dat xanh group", "dat xanh services"],
        "Phát Đạt": ["Phát Đạt", "PDR", "phat dat real estate", "phat dat corp"],
        "Hưng Thịnh": ["Hưng Thịnh", "hung thinh corp", "hung thinh land"],
        "Ecopark": ["ecopark"],
        "Him Lam": ["him lam"],
        "FLC": ["FLC"],
        "T&T Group": ["t&t group", "t&t land", "t&t homes", "t&t city", "Tập đoàn T&T"],
        "Sunshine Group": ["sunshine group", "sunshine homes", "Tập đoàn Sunshine"],
        "MIK Group": ["mik group", "mikgroup"],
        "ROX Group / TNR": ["rox group", "tnr holdings", "tng holdings", "Tập đoàn ROX"],
        "Cen Land": ["cen land", "cenland"],
        "Khải Hoàn Land": ["khai hoan land"],
        "Flamingo": ["flamingo holding", "flamingo holdings", "flamingo group", "Tập đoàn Flamingo", "liên danh Flamingo", "flamingo dai lai", "flamingo cat ba"],
        "Mường Thanh": ["Mường Thanh", "muong thanh group"],
        "Everland": ["everland"],
        "Sovico": ["sovico"],
        "GELEX": ["gelex"],
        "Viglacera": ["viglacera"],
        "Hòa Phát (real estate)": ["hoa phat"],
        "Đèo Cả": ["deo ca"],
        "Danko": ["danko group", "Tập đoàn Danko", "danko city"],
    },
    "North": {
        "BIM Group / BIM Land": ["bim group", "bim land"],
        "Văn Phú": ["Văn Phú", "van phu - invest", "van phu invest", "van phu real estate"],
        "Hà Đô": ["ha do group", "tap doan ha do", "HDG"],
        "Hải Phát": ["Hải Phát", "HPX", "hai phat invest", "hai phat land"],
        "Taseco": ["taseco", "tasecoland"],
        "CEO Group": ["ceo group", "c.e.o group", "Tập đoàn CEO", "Tập đoàn C.E.O"],
        "BRG Group": ["BRG"],
        "Geleximco": ["geleximco"],
        "Hateco": ["hateco"],
        "HUD": ["Tổng công ty HUD", "Tập đoàn HUD", "phát triển nhà và đô thị (HUD)", "HUD Sơn Tây"],
        "UDIC": ["UDIC"],
        "Handico": ["handico"],
        "Vinaconex": ["vinaconex"],
        "SJ Group (Sudico)": ["sj group", "sudico"],
        "Capital House": ["capital house"],
        "Tân Hoàng Minh": ["tan hoang minh"],
        "Tân Á Đại Thành / Meyland": ["tan a dai thanh", "meyland"],
        "Nam Cường": ["Tập đoàn Nam Cường", "nam cuong group"],
        "Lã Vọng": ["Tập đoàn Lã Vọng", "la vong group"],
        "BV Land / BV Group": ["bv land", "bv group", "Bách Việt Group"],
        "Hoàng Huy (TCH)": ["Hoàng Huy", "TCH"],
        "Doji Land": ["doji land", "dojiland", "Tập đoàn DOJI"],
        "Bitexco": ["bitexco"],
        "Ciputra": ["ciputra"],
        "Xuân Thiện": ["Xuân Thiện"],
        "Xuân Trường": ["Doanh nghiệp Xuân Trường", "Doanh nghiệp xây dựng Xuân Trường", "Tập đoàn Xuân Trường", "“ăn chay” Xuân Trường", "\"ăn chay\" Xuân Trường"],
        "Phúc Sơn": ["Tập đoàn Phúc Sơn", "phuc son group"],
        "Vạn Xuân Group": ["van xuan group"],
        "Dabaco": ["dabaco"],
        "Alphanam": ["alphanam"],
        "Eco Holdings": ["eco holdings"],
        "ParkCity": ["parkcity"],
        "Hanoi Corporation": ["hanoi corporation"],
    },
    "Central": {
        "Trung Nam (Trungnam Group)": ["trungnam", "trung nam group", "Tập đoàn Trung Nam", "Trung Nam Đạo Long"],
        "Trung Thủy": ["Tập đoàn Trung Thủy", "Trung Thủy Group", "trung thuy group", "của Trung Thủy"],
        "Crystal Bay": ["crystal bay"],
        "Hoàn Cầu Nha Trang": ["hoan cau nha trang"],
        "CNT Group": ["cnt group"],
        "Sun Frontier": ["sun frontier"],
        "Sơn Hải": ["Tập đoàn Sơn Hải", "son hai group"],
        "Trường Thịnh": ["Tập đoàn Trường Thịnh", "truong thinh group"],
        "Regal Group (Đất Xanh Miền Trung)": ["regal group", "Đất Xanh Miền Trung"],
    },
    "South": {
        "Phú Mỹ Hưng": ["phu my hung"],
        "An Gia": ["An Gia", "AGG"],
        "Gamuda Land": ["gamuda"],
        "KN Holdings": ["kn holdings", "kn cam ranh"],
        "Kim Oanh Group": ["kim oanh group", "Địa ốc Kim Oanh", "Tập đoàn Kim Oanh"],
        "SonKim Land": ["sonkim", "son kim land"],
        "Bcons": ["bcons"],
        "Đại Quang Minh / THACO": ["dai quang minh", "thaco", "Tập đoàn Trường Hải"],
        "Vạn Thịnh Phát": ["van thinh phat"],
        "DIC Corp": ["dic corp", "dic group", "DIG"],
        "Hodeco": ["hodeco"],
        "TTC Land": ["ttc land"],
        "Hưng Lộc Phát": ["hung loc phat"],
        "Kiến Á": ["Kiến Á", "kien a group"],
        "Van Phuc Group (Vạn Phúc City)": ["van phuc group", "van phuc city", "Tập đoàn Vạn Phúc"],
        "Phú Long": ["Địa ốc Phú Long", "Công ty Phú Long", "phu long real estate", "cùng Phú Long"],
        "Tiến Phước": ["Tiến Phước", "tien phuoc group"],
        "Trần Anh Group": ["tran anh group", "Tập đoàn Trần Anh"],
        "Thắng Lợi Group": ["thang loi group", "thang loi homes", "Tập đoàn Thắng Lợi"],
        "Cát Tường Group": ["cat tuong group", "Tập đoàn Cát Tường"],
        "LDG": ["ldg group", "ldg investment", "LDG"],
        "Quốc Cường Gia Lai": ["quoc cuong gia lai", "QCG"],
        "Hoàng Anh Gia Lai": ["hoang anh gia lai", "HAGL"],
        "Hoàng Quân": ["Địa ốc Hoàng Quân", "Tập đoàn Hoàng Quân", "Novaland, Hoàng Quân", "hoang quan group", "HQC"],
        "Lê Thành (social housing)": ["Địa ốc Lê Thành", "Tập đoàn Lê Thành", "Công ty Lê Thành"],
        "Phú Đông Group": ["phu dong group", "Tập đoàn Phú Đông", "Địa ốc Phú Đông"],
        "Danh Khôi": ["danh khoi"],
        "C-Holdings": ["c-holdings"],
        "OBC Holdings": ["obc holdings"],
        "Thủ Đức House": ["thu duc house", "thuduc house"],
        "Fideco": ["fideco"],
        "CII": ["CII"],
        "Alpha King": ["alpha king"],
        "Refico": ["refico"],
        "Thái Nam Land": ["thai nam land"],
        "Free Land": ["Free Land", "FreeLand"],
        "SAM Holdings": ["sam holdings"],
    },
    "Industrial parks": {
        "Kinh Bắc (KBC)": ["Kinh Bắc", "KBC", "kinh bac city"],
        "Becamex": ["becamex"],
        "VSIP": ["vsip"],
        "Sonadezi": ["sonadezi"],
        "IDICO": ["idico"],
        "Amata": ["amata"],
        "DEEP C": ["DEEP C", "Deep C"],
        "Long Hậu": ["KCN Long Hậu", "khu công nghiệp Long Hậu", "Công ty Long Hậu", "Long Hậu (LHG)", "LHG", "Long Hậu khởi công"],
        "Tân Tạo (ITA)": ["Tập đoàn Tân Tạo", "KCN Tân Tạo", "Đầu tư và Công nghiệp Tân Tạo", "ITACO", "Itaco"],
        "Saigontel": ["saigontel", "SGT"],
        "Sài Gòn VRG": ["sai gon vrg", "saigon vrg", "SIP Group"],
        "Nam Tân Uyên": ["nam tan uyen"],
        "Tín Nghĩa": ["Tổng công ty Tín Nghĩa", "Nhóm Tín Nghĩa", "tin nghia corp"],
        "Phước Hòa (PHR)": ["Cao su Phước Hòa", "PHR"],
        "BW Industrial": ["bw industrial"],
        "WHA": ["WHA"],
        "SLP / GLP": ["SLP", "GLP"],
        "Core5": ["core5"],
        "Mapletree": ["mapletree"],
        "Frasers": ["frasers"],
        "Hoàng Thịnh Đạt": ["hoang thinh dat"],
        "Shinec (Nam Cầu Kiền)": ["shinec", "Nam Cầu Kiền"],
        "Gaw NP Industrial": ["gaw np"],
        "KTG Industrial": ["ktg industrial"],
    },
    "Foreign": {
        "CapitaLand": ["capitaland"],
        "Keppel": ["keppel"],
        "Lotte": ["lotte"],
        "Sumitomo": ["sumitomo"],
        "Mitsubishi": ["mitsubishi estate", "mitsubishi corporation"],
        "Nomura Real Estate": ["nomura real estate"],
        "Hanwha": ["hanwha"],
        "Hongkong Land": ["hongkong land", "hong kong land"],
        "UOA": ["UOA"],
        "UOL": ["UOL"],
        "SP Setia": ["sp setia", "ecolakes my phuoc"],
        "Daewoo E&C": ["daewoo e&c", "THT Development"],
        "GS E&C": ["gs e&c"],
        "Tokyu": ["tokyu"],
        "Mitsui Fudosan": ["mitsui fudosan"],
        "Daiwa House": ["daiwa house"],
        "Hankyu Hanshin": ["hankyu hanshin"],
        "Kajima": ["kajima"],
        "Creed Group": ["creed group"],
        "Kusto": ["kusto"],
        "Berjaya": ["berjaya"],
        "City Developments (CDL)": ["city developments limited", "CDL"],
        "AEON Mall": ["aeon mall", "aeonmall"],
        "Central Retail": ["central retail"],
        "Trump Organization": ["trump organization", "trump tower", "trump international", "thap trump", "san golf trump"],
        "Warburg Pincus": ["warburg pincus"],
    },
}
DEVELOPERS = {name: words for group in DEVELOPER_GROUPS.values() for name, words in group.items()}
# matched too loosely before December 2026 (see _redevelop in tracker.py)
DEVELOPERS_RECHECK = {"An Gia", "Đất Xanh", "Phát Đạt", "Hưng Thịnh", "Văn Phú", "Hải Phát", "DIC Corp", "Kinh Bắc (KBC)"}
# places and other companies whose name contains a developer's name
_NOT_A_DEVELOPER = re.compile(r"(?:[Pp]hường|[Xx]ã|[Tt]hôn|[Đđ]ường|[Hh]uyện|[Tt]rấn) (?:Văn Phú|An Gia|Hưng Thịnh|Hải Phát|Kinh Bắc|Phát Đạt|Kiến Á|Xuân Thiện)"
                              r"|Hưng Thịnh Phát|[Vv]ùng Kinh Bắc|Văn Phú Quốc|WHA(?= ?[-–] ?World)")


def _dev_rule(words):
    exact = [x for w in words if w != w.lower() for x in (w, w.upper())]
    plain = [w for w in words if w == w.lower()]
    rx = lambda ws, edge: re.compile(rf"(?<![{edge}])(?:" + "|".join(map(re.escape, ws)) + rf")(?![{edge}])") if ws else None
    return exact, rx(exact, r"\wÀ-ỹ"), plain, rx(plain, "a-z0-9")


_DEV_RULES = {name: _dev_rule(words) for name, words in DEVELOPERS.items()}


def developer_positions(text: str):
    """(name, position) of every known developer named in the text."""
    text = _NOT_A_DEVELOPER.sub(lambda m: " " * len(m.group()), unicodedata.normalize("NFC", text or ""))
    norm = tagger.normalize(text)  # one space longer at the start
    out = []
    for name, (exact, exact_rx, plain, plain_rx) in _DEV_RULES.items():  # the "in" tests are only there for speed
        m = any(w in text for w in exact) and exact_rx.search(text)
        if m:
            out.append((name, m.start()))
            continue
        m = any(w in norm for w in plain) and plain_rx.search(norm)
        if m:
            out.append((name, max(0, m.start() - 1)))
    return out


DEFAULT_WATCHLIST = ["Vinhomes / Vingroup", "Masterise", "Nam Long", "Khang Điền", "Novaland", "Sun Group",
                     "Gamuda Land", "CapitaLand", "Keppel", "Ecopark", "Kinh Bắc (KBC)", "Becamex", "Đất Xanh"]

EVENTS = {
    "Launch / handover": ["mo ban", "ra mat", "ra hang", "khoi cong", "ban giao", "dong tho", "launch", "groundbreaking", "handover", "khanh thanh"],
    "Land & M&A": ["thau tom", "mua lai", "chuyen nhuong", "dau gia", "quy dat", "land bank", "nhan chuyen nhuong", "acquire", "acquisition", "m&a", "sap nhap", "rot von", "thoai von", "stake"],
    "Bonds & debt": ["trai phieu", "no vay", "khoan vay", "vay ", "dao han", "bond", "debt", "loan", "tin dung", "cham tra", "tai co cau no"],
    "Inspection & violations": ["thanh tra", "sai pham", "vi pham", "xu phat", "khoi to", "ket luan", "dieu tra", "thu hoi du an", "inspection", "violation", "fined"],
    "Results & shares": ["loi nhuan", "doanh thu", "lai rong", "thua lo", "bao cao tai chinh", "co phieu", "co tuc", "profit", "revenue", "earnings", "shares", "dividend"],
    "Approvals & planning": ["phe duyet", "chap thuan", "chu truong dau tu", "quy hoach", "approve", "approval"],
}


def developers(title: str, text: str):
    return [name for name, _ in developer_positions(f"{title}\n{text or ''}")]


def developer_events(title: str, summary: str):
    norm = tagger.normalize(f"{title} {summary}")
    return [e for e, words in EVENTS.items() if any(w in norm for w in words)]
