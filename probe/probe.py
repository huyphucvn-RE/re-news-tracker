import sys, json
sys.path.insert(0, ".")
import tracker
for src in json.load(open("sources.json"))["sources"]:
    if any(k in src["name"] for k in ["Tiền Phong", "Znews", "Báo Chính phủ - Kinh tế", "ex-PLO", "VietnamPlus"]):
        items, err = tracker._download(src)
        print("CFG", src["name"], "->", len(items), err)
        for it in items[:4]: print("     ", it["title"][:90], "|", it["url"][:90])
