# Real Estate News Tracker (v1.12)

Captures articles from real estate and business news RSS feeds, stores them in a local database (`articles.db`), tags each one, and shows a searchable list in your browser.

## Run it
Needs Python 3.9 or later (python.org), nothing else to install. Unzip the folder somewhere permanent, e.g. Documents.

**Every day, without thinking about it (recommended)**
- Windows: double-click `install-autostart-windows.bat` once. From then on the tracker starts quietly when you log in, fetches every hour, and you just open http://localhost:8765 (bookmark it). Undo with `uninstall-autostart-windows.bat`.
- Mac: double-click `install-autostart-mac.command` once (first time: right-click, Open).

**On your phone (same Wi-Fi as the computer)**
- Auto-start mode already allows this. Otherwise use `start-with-phone-windows.bat` / `start-with-phone-mac.command`.
- The page shows the phone address (like http://192.168.1.20:8765). Open it on the phone, then Share > Add to Home Screen.
- If Windows asks whether Python may use the network, allow "Private networks".
- Anyone on the same Wi-Fi could open it, so use this on home/office Wi-Fi, not public Wi-Fi.

**Just once**
- Windows: `start-windows.bat`. Mac: `start-mac.command`. Or `python3 tracker.py`.

## What you get
**Tabs**
- **Prices**: selling prices, rents, land prices, compensation and auction prices read from the full text of articles, by province and segment, with the evidence sentence and a median table. Export to Excel (CSV). Opens on **Comparables**: each price is tied to a project, property type and primary or secondary market, repeat reports are merged, and doubtful ones say why (several prices in one sentence, an old figure, an unusual level). Approve, edit or reject each one; approved prices stay after the article is older than 180 days and go to a real .xlsx file with a summary by project. Approvals are kept on the device where you make them (the computer and the phone page have separate lists).
- **Rates**: mortgage rates (fixed period and after it), social housing loans and deposits by bank, with term, conditions, the previous reading and the general market level by week. Read from articles, not from the banks' rate cards. A move of 0.5 points or more also shows in the Digest and the daily report.
- **Land prices**: the land price table and coefficient K for each priority province, with effective dates and links. The document list is `landprice.json`, checked by hand; newer official documents found by the tracker are flagged on the province's card.
- **Legal**: decrees, circulars, laws and provincial decisions on land prices, LURF/land rent, compensation, planning, housing and real estate business: document number, topics, effective date and the sentence that says what changes. 🆕 marks items new since your last visit.
- **Developers**: a drop-down of 156 developers (nationwide, North, Central, South, industrial parks, foreign) with search; tick the ones you follow, tap a name below the list to read only that one. Shows each developer's news grouped into launches, land & M&A, bonds & debt, inspections, results and approvals.
- **Daily report pop-up**: the first time you open the app each day, a short report pops up: your keyword alerts, top stories by region, new items on the trackers, legal documents, prices and your developers. Reopen it any time with **📰 Today**.
- **Trackers** (read by rules from headlines and article text; every figure shows the sentence it came from, so treat figures as leads to check):
  - *Projects*: one card per named project with stages seen (investment policy, 1/2000, 1/500, land allocation, permit, groundbreaking, launch, handover, inspection), size, units, developer and a news timeline.
  - *Deals*: M&A, project and land transfers, auctions with buyer, seller, asset, area, value (bn VND), stake and implied price per m².
  - *Supply pipeline*: launches, approvals to sell, groundbreakings and handovers with unit counts and handover dates, plus units by province and stage.
  - *Infrastructure*: metro, rail, ring roads, expressways, airports, bridges, ports with latest status, budget, target date and provinces.
  - *Planning approvals*: 1/2000, 1/500 and general plans, investment policy decisions, planning adjustments, land allocation and inspections, by province.
  - Each view filters by province, period and search, and exports to Excel (CSV).
- **Alerts & notes**: your own keyword alerts (a project, street, company, document number) and your notes and deal tags (📝 on any article: Deal lead, Comparable, Land bank, Model input…). On your computer notes are saved in the database; on the phone page notes and alerts stay on that phone.
- **Digest**: daily or weekly top stories for North / Central / South priority provinces, nationwide, legal, prices and your developers. "Copy as text" to paste into an email.

**News tab**
- **Real estate filter (on by default)**: every article is graded. *Real estate* = the headline is about property, land, planning/infrastructure or a property company. *Related* = property only in the summary, or rate/credit policy news that feeds your models. *Off-topic* = gold, stocks, fuel, FX, consumer goods etc.; hidden unless you choose "Everything".
- **Same story once**: when several papers carry the same story within 4 days, you see it once with "Also reported by: CafeF, Dân Trí…" links.
- **Search** across titles and summaries. Accents are optional, so `gia dat` finds `giá đất`.
- **Segment tags**: Residential, Office, Industrial, Retail, Land, Policy, Planning & infrastructure.
- **Signal tags**: Deals / M&A, Pricing & rents, Supply & new projects, Developers, Financing & bonds.
- **Province tags (📍)** for the 12 priority provinces: Hanoi, Hai Phong, Quang Ninh, Bac Ninh (North); Da Nang, Quang Nam, Quang Ngai (Central); HCMC, Dong Nai, Binh Duong, Long An, Ba Ria Vung Tau (South). Filter one province or a whole region. Old and post-2025-merger names both count (e.g. Thu Dau Mot tags Binh Duong; "Tay Ninh" tags Long An / Tay Ninh because new Tay Ninh includes Long An). Edit the lists in `tagger.py`.
- **Promotional flag**: sponsored articles and sales copy ("ưu đãi", "chiết khấu", "giá chỉ từ", "đẳng cấp thượng lưu"…) get a yellow "Promotional?" badge and drop in the priority order. Show them flagged, hide them, or show only them.
- **Priority score (P#)**: deals weigh most, then pricing, supply, land and policy; headline hits and priority provinces count extra; promotional articles lose points. Sort by "Priority first" to see the deal and pricing news at the top regardless of source.
- **Star** articles to keep a shortlist, filter by source and date, **Export CSV** (opens in Excel with Vietnamese intact).
- **Sources panel**: shows which sources worked at the last fetch. To add one, paste any link (an RSS feed, or a newspaper's section page such as a "Bất động sản" page) and press Add source: the app works out how to read it and shows a few headlines it found. Tick "Government source" for official sites. Pause or remove any source.
- **Official sources (🏛) come first**: government sites and gazettes (Công báo, ministries, provincial portals) get an Official badge, a blue left border, +4 priority points when they are about real estate, and the default sort "🏛 Official first" puts them above press items. The Digest and the daily report open with an Official block. Off-topic government items (staff rules, festivals) still drop out through the real estate filter. A provincial portal's items are tagged with its province even when the text doesn't name it. Numbered legal documents (e.g. 407/2026/NĐ-CP, 22/2026/QĐ-UBND) get a "Legal documents" tag in any source.

## Sources
`sources.json` holds 71 sources: 47 newspapers and legal sites, plus 24 official government sources (🏛): Công báo Chính phủ and Chính phủ Hệ thống văn bản, Báo Chính phủ Chính sách mới, Thanh tra Chính phủ, Bộ Xây dựng, Bộ Nông nghiệp và Môi trường, Công báo TP.HCM, Hải Phòng, Quảng Ngãi and Đồng Nai, Sở QH-KT TP.HCM, and the Đà Nẵng, Quảng Ngãi and Đồng Nai portals.
- `type: rss` reads the paper's official RSS feed.
- `type: html` is a page reader for papers without a usable feed: it opens the section page, picks the article links matching `pattern`, then opens up to 25 new articles per run to get their summary and date.
- `official: true` marks a government source; `province` tags a provincial source's items with its province.
- `checked: true` means the URL was opened and confirmed when the list was made. Unchecked ones come from the papers' own menus or RSS pages; the Sources panel tells you after the first fetch whether they work.
- A page reader breaks if a paper redesigns its site. The Sources panel then shows "no article links found".

Tagging is keyword based (`tagger.py`), in English and Vietnamese. Edit the keyword lists, then run `python3 tracker.py retag` to re-tag stored articles.

## Other commands
- `python3 tracker.py fetch` fetch only (for a Windows Task Scheduler / cron job)
- `python3 tracker.py export` write `articles.csv`
- `python3 tracker.py analyze 400` read the full text of up to 400 older articles (prices, legal, developers)
- `python3 tracker.py retag` re-apply tags after editing `tagger.py`

## Official sources (v1.11, 5 Dec 2026)
Tested from the GitHub runner on 5 Dec 2026. Added and working: Bộ Xây dựng (Chỉ đạo điều hành, Văn bản mới, Chiến lược quy hoạch, Tin tổng hợp, Quy hoạch kiến trúc), Bộ Nông nghiệp và Môi trường, Chính phủ Hệ thống văn bản (vanban.chinhphu.vn), Sở Quy hoạch - Kiến trúc TP.HCM (2 pages), Đà Nẵng portal, Quảng Ngãi portal, Đồng Nai portal (Chỉ đạo điều hành; Giá đất, đấu giá, đấu thầu; Kinh tế xã hội; Đầu tư dự án) and Công báo Đồng Nai.
- Công báo TP.HCM: the old RSS address now returns a web page, so it is read as a page from https://congbao.hochiminhcity.gov.vn/cong-bao/van-ban/van-ban-phap-luat-thanh-pho.
- Not reachable from GitHub's servers (time out, refuse or blocked): hanoi.gov.vn and its departments, bacninh.gov.vn, tayninh.gov.vn (Long An), haiphong.gov.vn portal (403), quangninh.gov.vn RSS page, vbpl.vn, Thư viện Pháp luật. Binh Duong and Ba Ria - Vung Tau portals are gone after the merger into TP.HCM. They may open from a computer in Vietnam: paste the link into Add source and tick Government source.
- Báo Chính phủ "Chỉ đạo, quyết định" page (added 25 Nov) no longer lists articles; replaced by the paper's "Chính sách mới" RSS feed.
- Fixes: "Add source" failed on every web page since v1.10 (a feed-check error was not caught); links with Vietnamese letters (Công báo TP.HCM) could not be opened.

## Maintenance (v1.10, 4 Dec 2026)
- Báo Xây dựng feeds write times as "+07"; these were read as 7 minutes ahead of UTC, so their articles looked up to 7 hours newer than they were and sat at the top of the lists. Fixed, and the stored times are repaired once when the app next opens the database. Any publish time more than 15 minutes in the future is now treated as a time-zone slip.
- Feeds with a stray "&" or control character are repaired and read instead of failing. A feed address that now returns a web page says so in the Sources panel.
- Faster: database indexes and cached headline words make the same-story check about 5x faster, the phone page build about 4x faster and the most-read report about 50x faster.
- Most-read snapshots older than 90 days are dropped (the Reports tab looks back 30 days at most).
