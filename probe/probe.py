import sys, re, urllib.request, urllib.error
sys.path.insert(0, ".")
import tracker
U = """https://plo.vn/rss.htm
https://plo.vn/nha-dat/thi-truong.htm
https://plo.vn/nha-dat/du-an.htm
https://plo.vn/rss/nha-dat.rss
https://plo.vn/rss/nha-dat-1.rss
https://plo.vn/rss/home.rss
https://plo.vn/rss/tin-moi-nhat.rss
https://plo.vn/plo/bat-dong-san.htm
https://plo.vn/plo/trang-dia-phuong/dia-oc.htm""".split()
for u in U:
    print("=" * 10, u, flush=True)
    try:
        req = urllib.request.Request(u, headers={"User-Agent": tracker.UA, "Accept-Language": "vi"})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(); print("final", r.geturl(), r.status, dict(r.headers).get("Content-Encoding"))
    except urllib.error.HTTPError as e:
        print("HTTP", e.code); continue
    except Exception as e:
        print("ERR", repr(e)); continue
    if raw[:2] == b"\x1f\x8b":
        import gzip; raw = gzip.decompress(raw)
    t = raw.decode("utf-8", "replace")
    print("len", len(t), "title", re.findall(r"<title>(.*?)</title>", t, re.S)[:2])
    print("canon", re.findall(r'rel="canonical"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*rel="canonical"', t)[:1])
    links = list(dict.fromkeys(re.findall(r'(?:https://plo\.vn)?/[^"\'\s<>]*?\d{9,}\.htm', t)))
    print("articles", len(links)); [print("   ", l) for l in links[:12]]
    rss = sorted(set(re.findall(r'[^"\'\s<>]*\.rss', t)))
    print("rss", rss[:60])
    if "<rss" in t[:500]:
        for x in re.findall(r"<item>.*?<title>(.*?)</title>.*?<link>(.*?)</link>", t, re.S)[:5]: print("   item", x)
