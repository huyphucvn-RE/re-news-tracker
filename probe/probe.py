import sys, re, collections, urllib.error, urllib.parse
sys.path.insert(0, ".")
import tracker
C = """
https://tienphong.vn/dia-oc/
https://znews.vn/bat-dong-san.html
https://baochinhphu.vn/kinh-te.htm
https://www.vietnamplus.vn/
https://www.vietnamplus.vn/rss/kinhte-311.rss
https://plo.vn/
https://plo.vn/dia-oc.htm
https://plo.vn/bat-dong-san.htm
https://plo.vn/kinh-te/dia-oc.htm
https://plo.vn/rss/dia-oc.rss
https://plo.vn/rss/home.rss
""".split()
for u in C:
    print("=" * 20, u, flush=True)
    try:
        raw = tracker._get(u)
    except urllib.error.HTTPError as e:
        print("HTTPError", e.code, e.headers.get("Location")); continue
    except Exception as e:
        print("ERR", repr(e)); continue
    t = raw.decode("utf-8", "replace")
    print("len", len(raw), "| head:", re.sub(r"\s+", " ", t[:300]))
    host = urllib.parse.urlparse(u).hostname
    hrefs = [urllib.parse.urljoin(u, h).split("#")[0] for h in re.findall(r'href\s*=\s*["\']([^"\']+)', t)]
    hrefs = [h for h in hrefs if host.replace("www.", "") in h]
    shapes = collections.Counter(re.sub(r"[a-z0-9-]{25,}", "SLUG", re.sub(r"\d{3,}", "N", urllib.parse.urlparse(h).path)) for h in hrefs)
    print("anchors", len(re.findall(r"<a\b", t, re.I)), "same-host hrefs", len(hrefs))
    for s, n in shapes.most_common(12): print("  shape", n, s)
    for h in list(dict.fromkeys(hrefs))[:400]:
        if re.search(r"\d{5,}", h) or "dia-oc" in h or "bat-dong-san" in h: print("  ", h)
    # section links
    for h in sorted(set(x for x in hrefs if not re.search(r"\d{6,}", x)))[:80]:
        print("  sec", h)

print("##### current config through tracker._download")
import json
for src in json.load(open("sources.json"))["sources"]:
    if any(k in src["url"] for k in ["tienphong","znews","baochinhphu.vn/kinh-te","plo.vn","vietnamplus"]):
        try:
            items, err = tracker._download(src)
            print("CFG", src["name"], "->", len(items), err)
            for it in (items or [])[:3]: print("     ", it.get("title","")[:80] if isinstance(it,dict) else it)
        except Exception as e: print("CFG", src["name"], "ERR", repr(e))
