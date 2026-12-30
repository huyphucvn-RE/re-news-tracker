"""Bank interest rates read from article text (rule based).

extract(title, text) returns one row per rate:
- bank     the bank named for the rate, or "Market" for a general level ("phổ biến 11-13%/năm")
- kind     mortgage | mortgage floating | social housing loan | deposit
- term     fixed-rate period of a mortgage or deposit term, in months ("12", "6-9"); empty if not stated
- rate / rate_high   % a year
- cond     why the rate may not apply to everyone (young buyers, one project, minimum balance...)
- snippet  the sentence it was read from

Left out on purpose: interbank, bonds, certificates of deposit, car and business loans, and changes ("giảm 0,5%").
"""
import re

import insights
import tagger

RULES_VERSION = 1

# name -> words looked for in accent-free text. Short names ("MB") are matched with capitals in the original text.
BANKS = {
    "Vietcombank": ["vietcombank", "ngoai thuong viet nam"], "BIDV": ["bidv"], "VietinBank": ["vietinbank"], "Agribank": ["agribank"],
    "Techcombank": ["techcombank"], "VPBank": ["vpbank"], "ACB": ["acb"], "Sacombank": ["sacombank"], "HDBank": ["hdbank"],
    "SHB": ["shb"], "VIB": ["vib"], "TPBank": ["tpbank"], "OCB": ["ocb"], "MSB": ["msb"], "SeABank": ["seabank"],
    "LPBank": ["lpbank", "lienvietpostbank"], "Eximbank": ["eximbank"], "Nam A Bank": ["nam a bank"], "Bac A Bank": ["bac a bank"],
    "PVcomBank": ["pvcombank"], "BVBank": ["bvbank"], "ABBANK": ["abbank"], "NCB": ["ncb"], "KienlongBank": ["kienlongbank"],
    "VietABank": ["vietabank", "viet a bank"], "Saigonbank": ["saigonbank"], "PGBank": ["pgbank"], "BaoViet Bank": ["baoviet bank", "baovietbank"],
    "Vikki Bank": ["vikki bank", "vikki"], "MBV": ["mbv"], "VCBNeo": ["vcbneo"], "GPBank": ["gpbank"], "SCB": ["scb"],
    "Cake": ["cake by vpbank"], "VRB": ["vrb"], "Shinhan Bank": ["shinhan"], "Woori Bank": ["woori"], "HSBC": ["hsbc"], "UOB": ["uob"],
    "Standard Chartered": ["standard chartered"], "KBank": ["kasikornbank", "kbank"], "Hong Leong Bank": ["hong leong"], "CIMB": ["cimb"],
}
_BANK_RE = re.compile(r"(?<![a-z0-9])(" + "|".join(sorted((re.escape(w) for ws in BANKS.values() for w in ws), key=len, reverse=True)) + r")(?![a-z0-9])")
_BY_WORD = {w: b for b, ws in BANKS.items() for w in ws}
_MB_RE = re.compile(r"(?<![\w-])(?:MB|MBBank|MB Bank)(?![\w-])")

_N = r"\d{1,2}(?:[.,]\d{1,2})?"
_RATE_RE = re.compile(rf"(?<![\d.,])({_N})\s*%?\s*(?:(?:-|–|đến|tới)\s*({_N})\s*)?%(\s*(?:/|một|mỗi|trong một)\s*năm)?", re.I)
_TERM_RE = re.compile(r"(?<![\d.,/])(\d{1,2}(?:\s*(?:-|–|,|và|đến|hoặc)\s*\d{1,2})*)\s*(tháng|năm)(?!\s*(?:/|\d|qua|gần|tuổi))", re.I)

_SKIP = re.compile(r"lien ngan hang|trai phieu|tin phieu|chung chi tien gui|co tuc|co phieu|loi suat|lam phat|tang truong|gdp|\bfed\b|\becb\b|\bboj\b|tin dung den|"
                   r"nang lai|vay mua (?:xe|oto|o to)|san xuat,? kinh doanh|du an xanh|ho tro lai suat|tai cap von|tai chiet khau|the tin dung|ngoai te|usd|"
                   r"ty suat|no xau|cho vay binh quan cung ky|doanh nghiep nho|sme")
_MORTGAGE = re.compile(r"vay mua (?:nha|can ho|bat dong san|bds)|cho vay mua|lai vay mua|mua nha|vay nha|vay bat dong san|cho vay bat dong san|vay mua dat|vay the chap|chuyen khoan vay")
_LOAN = re.compile(r"\bvay\b|\btin dung\b")
_DEPOSIT = re.compile(r"huy dong|tiet kiem|tien gui|gui tien|\bgui\b|tai quay|truc tuyen|linh lai|linh cuoi ky")
_SOCIAL = re.compile(r"nha o xa hoi|noxh")
_FLOAT = re.compile(r"tha noi|sau uu dai|sau thoi gian uu dai|het uu dai")
_MARKET = re.compile(r"pho bien|binh quan|mat bang|dao dong|cac ngan hang|nhieu ngan hang|co noi|thi truong")
_OLD = re.compile(r"sau (?:gan |hon )?.{0,25}duy tri")
_EXTREME = re.compile(r"co noi|co ngan hang|chi tu|khoi diem|duoi|len den|len toi|chao den|cao nhat|thap nhat")
_DELTA = re.compile(r"(?<![a-z])(?:giam|tang|ha|cong|cong them|them|bot|bien do|chenh|ho tro|thap hon|cao hon)(?: lai suat)?(?: cho vay)?(?: tu| khoang| toi| den| gan| hon| them| toi da)*\s*$")
_CONDS = [("young buyers", re.compile(r"(?:duoi|tu|den) \d\d tuoi|nguoi tre|tuoi tro xuong")),
          ("one project or developer", re.compile(r"vinhomes|sunshine|masterise|novaland|aqua city|du an cua|tai \d+ du an|tai du an|khach hang mua nha tai|chu dau tu")),
          ("priority customers", re.compile(r"khach hang uu tien|nhom uu tien|hoi vien")),
          ("minimum balance", re.compile(r"so du|tu \d+ (?:ty|trieu)|toi thieu|dac biet")),
          ("special programme", re.compile(r"goi (?:vay|tin dung)|chuong trinh|quy mo"))]


def _f(s):
    return float(s.replace(",", "."))


def _norm(s):
    """Accent-free text of the same length as s, so positions match."""
    import unicodedata
    out = []
    for ch in unicodedata.normalize("NFC", s):
        c = "d" if ch in "đĐ" else unicodedata.normalize("NFD", ch)[0].lower()
        out.append(c if len(c) == 1 else ch)
    return "".join(out)


def _banks(sent, low):
    found = [(m.start(), _BY_WORD[m.group(1)]) for m in _BANK_RE.finditer(low)] + [(m.start(), "MB") for m in _MB_RE.finditer(sent)]
    out = []
    for pos, b in sorted(found):
        if not out or out[-1][1] != b:
            out.append((pos, b))
    return out


def _terms(sent, low):
    out = []
    for m in _TERM_RE.finditer(sent):
        nums = [int(x) for x in re.findall(r"\d+", m.group(1))]
        if m.group(2).lower() == "năm":
            nums = [n * 12 for n in nums]
        lead = low[max(0, m.start() - 22):m.start()]
        # a loan's length ("vay tới 35 năm") is not its fixed-rate period
        if max(nums) > 60 or re.search(r"thoi han vay|thoi gian vay|vay toi|vay len toi|toi da|keo dai|an han|an han no goc", lead):
            continue
        sep = "-" if re.search(r"[-–]|đến", m.group(1)) else ","
        out.append((m.start(), m.end(), sep.join(str(n) for n in nums)))
    return out


def _kind(low, context):
    if _DEPOSIT.search(low) and not _MORTGAGE.search(low):
        # "lãi suất huy động ..., lãi suất cho vay ..." in one sentence is settled per rate in extract()
        return "deposit"
    if _MORTGAGE.search(low):
        return "mortgage"
    return context


def extract(title, text):
    title = title or ""
    tlow = _norm(title)
    if not re.search(r"lai suat|lai vay|vay mua nha|tiet kiem|tien gui|\bvay\b", tlow + " " + _norm(text or "")[:1500]):
        return []
    title_banks = {b for _, b in _banks(title, tlow)}
    context = _kind(tlow, "")
    out, seen, last_banks, last_term = [], set(), [], ""
    for sent in insights.sentences(f"{title}.\n{text or ''}"):
        low = _norm(sent)
        banks = _banks(sent, low)
        k = _kind(low, None)
        if k:
            context = k
        elif re.search(r"\bcho vay\b", low):
            context = "loan"
        kind = context
        if kind not in ("deposit", "mortgage") or _SKIP.search(low) or _OLD.search(low):
            last_banks = [b for _, b in banks]
            continue
        rates = [m for m in _RATE_RE.finditer(sent)]
        if not any(m.group(3) for m in rates):  # "%/năm" must appear, or it may be a share or a growth rate
            last_banks = [b for _, b in banks] or last_banks
            continue
        terms = _terms(sent, low)
        term_first = bool(terms and rates and terms[0][0] < rates[0].start())
        for i, m in enumerate(rates):
            lo, hi = _f(m.group(1)), _f(m.group(2)) if m.group(2) else None
            nxt = rates[i + 1].start() if i + 1 < len(rates) else len(sent)
            prv = rates[i - 1].end() if i else 0
            if hi is not None and hi <= lo:
                hi = None
            if re.match(r"\s*(?:/năm\s*)?(?:xuống|còn|lên|về)(?:\s+(?:còn|mức|chỉ))*\s*\d", sent[m.end():]):
                continue  # the old rate in "từ 5,75% xuống 5,55%/năm"
            if _DELTA.search(low[max(0, m.start() - 30):m.start()]) and not re.search(r"(?:xuong|con|len|ve)\s*$", low[:m.start()]):
                continue
            this = kind
            near = low[prv:m.start()]
            if "bien do" in near:  # the margin over the base rate, not a rate
                continue
            if _LOAN.search(near) and not _DEPOSIT.search(near) and _MORTGAGE.search(low):
                this = "mortgage"
            elif _DEPOSIT.search(near) and not _LOAN.search(near):
                this = "deposit"
            if this == "mortgage":
                if not 2 <= lo <= 20:
                    continue
                if _FLOAT.search(low[prv:m.end() + 25]) and not re.search(r"co dinh", near):
                    this = "mortgage floating"
                elif _SOCIAL.search(low):
                    this = "social housing loan"
            elif not 0.1 <= lo <= 12:
                continue
            # bank: those named since the previous rate, else the last one named, else the headline's only bank
            who = [b for p, b in banks if prv <= p < m.start()]
            if not who:
                before = [b for p, b in banks if p < m.start()]
                who = before[-1:] or ([b for _, b in banks] if len(banks) == 1 else [])
                if before and i and out and out[-1]["snippet"] == sent[:400]:
                    who = [o["bank"] for o in out if o["snippet"] == sent[:400] and o["_i"] == i - 1] or who
            if not who and len(last_banks) == 1 and not _MARKET.search(low):
                who = last_banks
            if not who and len(title_banks) == 1:
                who = list(title_banks)
            if not who:
                if not _MARKET.search(low) and not (this == "mortgage floating"):
                    continue
                who = ["Market"]
            if len(who) > 6:
                continue
            after = [t for t in terms if m.end() <= t[0] < nxt]
            prior = [t for t in terms if prv <= t[0] < m.start()]
            pick = (prior[-1:] or ([] if i else after[:1])) if term_first else after[:1]
            term = pick[0][2] if pick and this != "mortgage floating" else ""
            if term:
                last_term = term
            elif "ky han nay" in low[m.end():]:
                term = last_term
            conds = [n for n, rx in _CONDS if rx.search(low)]
            if who == ["Market"] and _EXTREME.search(low[prv:m.start()]):
                conds.insert(0, "lowest or highest quoted")
            cond = ", ".join(conds)
            for b in dict.fromkeys(who):
                key = (b, this, term, lo, hi)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"bank": b, "kind": this, "term": term, "rate": lo, "rate_high": hi, "cond": cond,
                            "snippet": sent[:400], "_i": i})
        last_banks = [b for _, b in banks] or last_banks
    for o in out:
        o.pop("_i")
    return out
