// v1.12: inputs for the financial model. Price comparables (approve, edit, reject, Excel), bank rates, land price tables and K.
// Works with the local server and the online page (site-shim.js).
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const get = async (u) => (await fetch(u)).json();
  const post = async (u, b) => (await fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) })).json();
  const day = (iso) => { const m = /^(\d{4})-(\d\d)-(\d\d)$/.exec(iso || ""); return m ? `${m[3]}/${m[2]}/${m[1]}` : iso ? new Date(iso).toLocaleDateString("en-GB") : ""; };
  const localDate = (d) => new Date(d).toLocaleDateString("en-CA");  // yyyy-mm-dd in this device's time zone
  const num = (v, d = 2) => (v == null || v === "" ? "" : (+v).toLocaleString(undefined, { maximumFractionDigits: d }));
  const norm = (t) => (t || "").toLowerCase().replace(/đ/g, "d").normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  const opt = (vals, cur, all) => `<option value="">${all}</option>` + vals.map((v) => `<option ${v === cur ? "selected" : ""}>${esc(v)}</option>`).join("");
  const uniq = (a) => [...new Set(a.filter(Boolean))].sort();
  const median = (a) => { const s = [...a].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
  const link = (x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>`;

  // ------------------------------------------------------------ Prices tab: comparables + all observations
  let C = null, view = "comps";
  const cf = { status: "ready", kind: "", asset: "", province: "", market: "", q: "", show: 60 };
  const STATUS = { ready: "Ready to use", check: "Needs checking", average: "Market averages", approved: "Approved", rejected: "Rejected" };
  const STATUS_HELP = {
    ready: "The project, property type and province were read clearly. Read the sentence, then approve the ones you want in your model.",
    check: "Something about these is uncertain. The reason is shown on each one. Correct it with Edit, or reject it.",
    average: "Area or market averages, not a single project. Useful as a cross-check on your comparables.",
    approved: "Your approved comparables. They stay here even after the article is older than 180 days.",
    rejected: "Rejected prices. Undo brings one back.",
  };
  const ASSETS = ["Apartment", "Townhouse / villa", "Land plot", "Social housing", "Office", "Retail", "Industrial"];
  const KEEP = ["value", "value_high", "currency", "unit", "per", "label", "ckind", "province", "snippet", "title", "url", "source", "published", "basis", "issues"];
  const keyOf = (r) => [r.url, r.value, r.value_high || "", r.label].join("|");
  const mid = (r) => (r.value_high ? (r.value + r.value_high) / 2 : r.value);
  const range = (r) => num(r.value) + (r.value_high ? "–" + num(r.value_high) : "");

  async function loadComps() {
    const [p, rv] = await Promise.all([get("/api/prices?days=180"), get("/api/comp")]);
    const groups = {};
    p.prices.filter((r) => r.comp).forEach((r) => (groups[r.grp] = groups[r.grp] || []).push(r));
    const used = new Set();
    const items = Object.values(groups).map((g) => {
      const best = g.find((r) => !r.issues) || g[0];  // the clearest of the repeat reports
      const hit = g.map(keyOf).find((k) => rv.reviews[k]);
      g.map(keyOf).forEach((k) => rv.reviews[k] && used.add(k));
      return make(best, hit || keyOf(best), rv.reviews[hit], uniq(g.map((r) => r.source)).length);
    });
    Object.entries(rv.reviews).forEach(([k, d]) => { if (!used.has(k) && d.row) items.push(make(d.row, k, d, 1)); });  // approved, now older than the window
    return items.sort((a, b) => (a.published < b.published ? 1 : -1));
  }

  function make(row, key, review, papers) {
    const it = Object.assign({}, row, { key, papers, note: "" });
    if (review) ["project", "asset", "market", "note"].forEach((f) => (it[f] = review[f] || ""));
    it.status = review ? review.status : it.basis === "average" ? "average" : it.basis === "project" && !it.issues ? "ready" : "check";
    it.home = review ? (row.basis === "average" ? "average" : row.basis === "project" && !row.issues ? "ready" : "check") : it.status;
    return it;
  }

  async function saveReview(it, status, patch) {
    Object.assign(it, patch || {});
    const row = Object.fromEntries(KEEP.map((k) => [k, it[k]]));
    const r = await post("/api/comp", { k: it.key, data: status ? { status, project: it.project, asset: it.asset, market: it.market, note: it.note, row } : null });
    if (!r.ok) { alert("Not saved: " + (r.error || "unknown error")); return; }
    if (status) it.status = status; else C = await loadComps();  // undo: back to what was read from the article
  }

  async function pricesTab(el) {
    el.innerHTML = `<div class="row" style="margin-bottom:8px"><span class="chip ${view === "comps" ? "on" : ""}" data-pv="comps">Comparables</span><span class="chip ${view === "all" ? "on" : ""}" data-pv="all">All prices read</span></div><div id="pvBody"></div>`;
    el.querySelectorAll("[data-pv]").forEach((c) => (c.onclick = () => { view = c.dataset.pv; pricesTab(el); }));
    if (view === "all") return window.allPrices($("pvBody"));
    $("pvBody").innerHTML = '<div class="empty">Loading…</div>';
    C = await loadComps();
    compsView($("pvBody"));
  }

  const passes = (r) => (!cf.kind || r.ckind === cf.kind) && (!cf.asset || r.asset === cf.asset) && (!cf.province || r.province === cf.province)
    && (!cf.market || (cf.market === "unknown" ? !r.market : r.market === cf.market)) && (!cf.q || norm([r.project, r.title, r.snippet, r.note].join(" ")).includes(norm(cf.q)));

  function compsView(el) {
    const hits = C.filter(passes), rows = hits.filter((r) => r.status === cf.status);
    const n = (s) => hits.filter((r) => r.status === s).length;
    el.innerHTML = `<div class="chips" style="margin:0 0 8px">${Object.entries(STATUS).map(([k, v]) => `<span class="chip ${cf.status === k ? "on" : ""}" data-st="${k}">${v}<span class="n">${n(k)}</span></span>`).join("")}</div>
      <div class="row cfRow">
        <select id="cfKind">${opt(uniq(C.map((r) => r.ckind)), cf.kind, "All price types")}</select>
        <select id="cfAsset">${opt(uniq(C.map((r) => r.asset)), cf.asset, "All property types")}</select>
        <select id="cfProv">${opt(uniq(C.map((r) => r.province)), cf.province, "All provinces")}</select>
        <select id="cfMk"><option value="">Primary and secondary</option>${[["primary", "Primary only"], ["secondary", "Secondary only"], ["unknown", "Not stated"]].map(([v, l]) => `<option value="${v}" ${cf.market === v ? "selected" : ""}>${l}</option>`).join("")}</select>
        <input id="cfQ" type="search" placeholder="Search project or place" value="${esc(cf.q)}" style="flex:1;min-width:160px">
        <button id="cfX">Export to Excel</button>
      </div>
      <p class="meta">${STATUS_HELP[cf.status]} Values in million VND unless marked USD.</p>
      ${cf.status === "approved" ? summary(rows) : ""}
      ${rows.slice(0, cf.show).map(card).join("") || `<div class="empty">${cf.status === "approved" ? "Nothing approved yet. Approve prices in Ready to use and they collect here." : "Nothing here with these filters."}</div>`}
      ${rows.length > cf.show ? `<div class="row" style="justify-content:center"><button id="cfMore">Show more (${rows.length - cf.show} left)</button></div>` : ""}`;
    const redo = () => compsView(el);
    el.querySelectorAll("[data-st]").forEach((c) => (c.onclick = () => { cf.status = c.dataset.st; cf.show = 60; redo(); }));
    [["cfKind", "kind"], ["cfAsset", "asset"], ["cfProv", "province"], ["cfMk", "market"]].forEach(([id, f]) => ($(id).onchange = (e) => { cf[f] = e.target.value; cf.show = 60; redo(); }));
    let t; $("cfQ").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { cf.q = e.target.value; redo(); const i = $("cfQ"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }, 300); };
    $("cfX").onclick = () => exportComps(hits);
    if ($("cfMore")) $("cfMore").onclick = () => { cf.show += 60; redo(); };
    const byKey = Object.fromEntries(rows.map((r) => [r.key, r]));
    el.querySelectorAll("[data-act]").forEach((b) => (b.onclick = async () => {
      const it = byKey[b.closest(".comp").dataset.k], a = b.dataset.act;
      if (a === "edit") return editComp(it, redo);
      b.disabled = true;
      await saveReview(it, a === "undo" ? null : a);
      redo();
    }));
  }

  function card(r) {
    const done = r.status === "approved" || r.status === "rejected";
    return `<div class="comp" data-k="${esc(r.key)}"><div class="top"><div>
        <b>${esc(r.project || (r.home === "average" ? "Market average" : "Project not named"))}</b>
        <div class="tags" style="margin-top:3px"><span class="sig">${esc(r.ckind)}</span>${r.asset && r.asset !== "Social housing" ? `<span class="sig">${esc(r.asset)}</span>` : ""}${r.market ? `<span class="sig">${r.market}</span>` : ""}${r.province ? `<span class="prov">${esc(r.province)}</span>` : ""}</div></div>
        <div class="val">${range(r)}<div class="meta" style="margin:0;font-weight:400">${esc(r.label)}</div></div></div>
      <div class="s" style="margin:6px 0 2px">“${esc(r.snippet)}”</div>
      <div class="meta" style="margin:0">${link(r)} · ${esc(r.source)} · ${day(r.published)}${r.papers > 1 ? ` · ${r.papers} papers` : ""}</div>
      ${r.issues && !done ? `<div class="why">Check: ${esc(r.issues)}</div>` : ""}
      ${r.note ? `<div class="mynote">📝 ${esc(r.note)}</div>` : ""}
      <div class="acts">${done ? '<button data-act="edit">Edit</button><button data-act="undo">Undo</button>'
        : '<button data-act="approved" class="primary">Approve</button><button data-act="edit">Edit</button><button data-act="rejected">Reject</button>'}</div></div>`;
  }

  function editComp(it, done) {
    const box = document.createElement("div");
    box.className = "modal";
    box.innerHTML = `<div class="mbox"><div class="row" style="justify-content:space-between"><h3 style="margin:0">${range(it)} ${esc(it.label)}</h3><button id="ecX" aria-label="Close">✕</button></div>
      <p class="meta">“${esc(it.snippet)}”</p>
      <label class="fld">Project<input id="ecP" value="${esc(it.project)}"></label>
      <label class="fld">Property type<select id="ecA">${opt(ASSETS, it.asset, "Not stated")}</select></label>
      <label class="fld">Market<select id="ecM"><option value="">Not stated</option>${["primary", "secondary"].map((m) => `<option ${it.market === m ? "selected" : ""}>${m}</option>`).join("")}</select></label>
      <label class="fld">Note for your model<input id="ecN" value="${esc(it.note)}" placeholder="e.g. excludes VAT, net area"></label>
      <div class="row" style="justify-content:flex-end;margin-top:12px"><button id="ecC">Cancel</button><button id="ecS" class="primary">Save and approve</button></div></div>`;
    document.body.appendChild(box);
    const close = () => box.remove();
    $("ecX").onclick = $("ecC").onclick = close;
    $("ecS").onclick = async () => {
      $("ecS").disabled = true;
      await saveReview(it, "approved", { project: $("ecP").value.trim(), asset: $("ecA").value, market: $("ecM").value, note: $("ecN").value.trim() });
      close(); done();
    };
  }

  const summarise = (rows) => {
    const g = {};
    rows.forEach((r) => { const k = [r.project || "Not named", r.province, r.asset, r.market, r.ckind, r.label].join("|"); (g[k] = g[k] || []).push(r); });
    return Object.entries(g).map(([k, v]) => k.split("|").concat([Math.min(...v.map((r) => r.value)), median(v.map(mid)), Math.max(...v.map((r) => r.value_high || r.value)), v.length, v.map((r) => r.published).sort().pop()]))
      .sort((a, b) => a[1].localeCompare(b[1]) || a[0].localeCompare(b[0]));
  };

  function summary(rows) {
    if (!rows.length) return "";
    return `<div class="card"><b>Summary by project</b><table><tr><th>Project</th><th>Province</th><th>Property</th><th>Market</th><th>Low</th><th>Median</th><th>High</th><th>Unit</th><th>Prices</th></tr>
      ${summarise(rows).map((s) => `<tr><td>${esc(s[0])}</td><td>${esc(s[1])}</td><td>${esc(s[2])}</td><td>${esc(s[3])}</td><td>${num(s[6])}</td><td><b>${num(s[7])}</b></td><td>${num(s[8])}</td><td>${esc(s[5])}</td><td>${s[9]}</td></tr>`).join("")}</table></div>`;
  }

  function exportComps(rows) {
    const cols = [["Date", 11, "d"], ["Project", 26], ["Province", 14], ["Property type", 16], ["Market", 11], ["Price type", 18], ["Low", 10, "n"], ["High", 10, "n"], ["Midpoint", 10, "n"], ["Unit", 18],
      ["Papers", 8, "n"], ["Points to check", 34], ["Your note", 24], ["Evidence sentence", 70], ["Source", 16], ["Article", 50], ["Link", 40, "link"]].map(([h, w, t]) => ({ h, w, t }));
    const line = (r) => [localDate(r.published), r.project, r.province, r.asset, r.market, r.ckind, r.value, r.value_high || r.value, mid(r), r.label, r.papers, r.issues, r.note, r.snippet, r.source, r.title, r.url];
    const of = (s) => rows.filter((r) => r.status === s);
    window.xlsxDownload(`price-comparables-${localDate(Date.now())}.xlsx`, [
      { name: "Approved", cols, rows: of("approved").map(line) },
      { name: "Approved summary", cols: [["Project", 26], ["Province", 14], ["Property type", 16], ["Market", 11], ["Price type", 18], ["Unit", 18], ["Low", 10, "n"], ["Median", 10, "n"], ["High", 10, "n"], ["Prices", 8, "n"], ["Latest", 11, "d"]].map(([h, w, t]) => ({ h, w, t })),
        rows: summarise(of("approved")).map((s) => s.slice(0, 10).concat([localDate(s[10])])) },
      { name: "Ready, not approved", cols, rows: of("ready").map(line) },
      { name: "Market averages", cols, rows: of("average").map(line) },
      { name: "Needs checking", cols, rows: of("check").map(line) },
    ]);
  }

  // ------------------------------------------------------------ Rates
  const rf = { kind: "mortgage" };
  const KINDS = { mortgage: "Mortgage, fixed period", "mortgage floating": "Mortgage, after the fixed period", "social housing loan": "Social housing loans", deposit: "Deposits" };
  const pct = (r) => range(r) + "%";
  const change = (r) => (r.was == null ? "" : Math.abs(r.rate - r.was) < 0.005 ? "no change" : `${r.rate > r.was ? "▲ +" : "▼ −"}${num(Math.abs(r.rate - r.was))} pts`);

  async function ratesTab(el) {
    const R = (await get("/api/rates?days=365")).rates.map((r) => Object.assign(r, { value: r.rate, value_high: r.rate_high }));
    const draw = () => {
      const rows = R.filter((r) => r.kind === rf.kind);
      const from = {};  // the latest article per bank, term and conditions (it may quote more than one rate)
      const banks = rows.filter((r) => {
        const k = [r.bank, r.term, r.cond].join("|");
        return r.bank !== "Market" && (from[k] = from[k] || r.article_id) === r.article_id;
      });
      const market = rows.filter((r) => r.bank === "Market");
      const old = Date.now() - 45 * 864e5;
      const moves = R.filter((r) => r.was != null && Math.abs(r.rate - r.was) >= 0.5 && Date.now() - new Date(r.published) < 7 * 864e5);
      el.innerHTML = `<div class="row"><div class="chips" style="margin:0;flex:1">${Object.entries(KINDS).map(([k, v]) => `<span class="chip ${rf.kind === k ? "on" : ""}" data-rk="${k}">${v}<span class="n">${R.filter((r) => r.kind === k).length}</span></span>`).join("")}</div><button id="rtX">Export to Excel</button></div>
        <p class="meta">Rates in % a year, read from news articles, not from the banks' own rate cards. Check the conditions and the sentence before using a rate.</p>
        ${moves.length ? `<div class="notice"><b>Moved by 0.5 points or more this week:</b> ${moves.map((r) => `${esc(r.bank)} ${esc(r.kind)}${r.term ? " " + esc(r.term) + " months" : ""} ${num(r.was)}% to ${num(r.rate)}%`).join("; ")}</div>` : ""}
        <div class="card"><b>General market level</b> <span class="meta">as described in the articles, by week</span>${chart(market.filter((r) => !/lowest or highest/.test(r.cond)))}</div>
        <div class="card"><b>Latest by bank</b>${banks.length ? `<table class="ptable"><tr><th>Bank</th><th>${rf.kind === "deposit" ? "Term" : "Fixed for"} (months)</th><th>Rate</th><th>Change</th><th>Conditions</th><th>Reported</th></tr>
          ${banks.sort((a, b) => a.bank.localeCompare(b.bank)).map((r) => `<tr><td><b>${esc(r.bank)}</b></td><td>${esc(r.term) || '<span class="meta">not stated</span>'}</td><td><b>${pct(r)}</b></td><td>${change(r)}</td><td>${esc(r.cond)}</td>
            <td>${day(r.published)}${new Date(r.published) < old ? ' <span class="relb">over 45 days old</span>' : ""}<br><span class="meta">${link(r)}</span></td></tr>`).join("")}</table>` : '<div class="meta">No bank-by-bank rates of this kind in the articles yet.</div>'}</div>
        <details><summary>Every reading (${rows.length})</summary><table class="ptable"><tr><th>Date</th><th>Bank</th><th>Rate</th><th>Sentence</th></tr>${rows.slice(0, 200).map((r) => `<tr><td>${day(r.published)}</td><td>${esc(r.bank)}</td><td><b>${pct(r)}</b></td><td>“${esc(r.snippet)}”<div class="meta">${link(r)} · ${esc(r.source)}</div></td></tr>`).join("")}</table></details>`;
      el.querySelectorAll("[data-rk]").forEach((c) => (c.onclick = () => { rf.kind = c.dataset.rk; draw(); }));
      hover(el);
      $("rtX").onclick = () => window.xlsxDownload(`bank-rates-${localDate(Date.now())}.xlsx`, Object.entries(KINDS).map(([k, v]) => ({
        name: v.replace(",", ""), cols: [["Date", 11, "d"], ["Bank", 18], ["Months", 10], ["Rate, % a year", 12, "n"], ["Up to, % a year", 12, "n"], ["Previous", 10, "n"], ["Previous date", 12, "d"], ["Conditions", 32], ["Evidence sentence", 70], ["Source", 16], ["Link", 40, "link"]].map(([h, w, t]) => ({ h, w, t })),
        rows: R.filter((r) => r.kind === k).map((r) => [localDate(r.published), r.bank, r.term, r.rate, r.rate_high, r.was, r.was_date ? localDate(r.was_date) : "", r.cond, r.snippet, r.source, r.url]) })));
    };
    draw();
  }

  const monday = (iso) => { const d = new Date(iso); d.setHours(12, 0, 0, 0); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return localDate(d); };

  // one series: weekly median of the quoted levels, with a bar from the lowest to the highest level quoted that week
  function chart(rows) {
    const g = {};
    rows.forEach((r) => (g[monday(r.published)] = g[monday(r.published)] || []).push(r));
    const wk = Object.entries(g).sort().map(([w, v]) => ({ w, n: v.length, mid: median(v.map(mid)), lo: Math.min(...v.map((r) => r.value)), hi: Math.max(...v.map((r) => r.value_high || r.value)) }));
    if (!wk.length) return '<div class="meta">No general level reported yet.</div>';
    if (wk.length < 2) return `<div class="meta">Week of ${day(wk[0].w)}: <b>${num(wk[0].mid)}%</b> (quoted ${num(wk[0].lo)} to ${num(wk[0].hi)}%). The trend line starts once there are two weeks.</div>`;
    const W = Math.max(300, Math.min(680, ($("toolView").clientWidth || 680) - 26)), H = 210, L = 38, R = 48, T = 14, B = 26;
    const t = wk.map((p) => +new Date(p.w)), t0 = t[0], t1 = t[t.length - 1];
    let lo = Math.floor(Math.min(...wk.map((p) => p.lo)) - 0.5), hi = Math.ceil(Math.max(...wk.map((p) => p.hi)) + 0.5);
    const step = Math.max(1, Math.ceil((hi - lo) / 5));
    const x = (v) => L + ((v - t0) / (t1 - t0)) * (W - L - R), y = (v) => T + ((hi - v) / (hi - lo)) * (H - T - B);
    const ticks = []; for (let v = lo; v <= hi; v += step) ticks.push(v);
    const every = Math.ceil(wk.length / (W < 480 ? 4 : 6));
    const last = wk[wk.length - 1];
    return `<div class="viz"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Weekly median of quoted rates">
      ${ticks.map((v) => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--grid)"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end" font-size="11" fill="var(--mute)">${v}%</text>`).join("")}
      ${wk.map((p, i) => (i % every ? "" : `<text x="${x(t[i])}" y="${H - 8}" text-anchor="middle" font-size="11" fill="var(--mute)">${day(p.w).slice(0, 5)}</text>`)).join("")}
      ${wk.map((p, i) => `<line x1="${x(t[i])}" x2="${x(t[i])}" y1="${y(p.lo)}" y2="${y(p.hi)}" stroke="var(--s1)" stroke-opacity=".28" stroke-width="6" stroke-linecap="round"/>`).join("")}
      <polyline points="${wk.map((p, i) => x(t[i]) + "," + y(p.mid)).join(" ")}" fill="none" stroke="var(--s1)" stroke-width="2" stroke-linejoin="round"/>
      ${wk.map((p, i) => `<circle cx="${x(t[i])}" cy="${y(p.mid)}" r="4.5" fill="var(--s1)" stroke="var(--card)" stroke-width="2"/>`).join("")}
      <text x="${x(t1) + 9}" y="${y(last.mid) + 4}" font-size="12" font-weight="600" fill="var(--ink)">${num(last.mid)}%</text>
      ${wk.map((p, i) => `<rect data-tip="Week of ${day(p.w)}: median ${num(p.mid)}%, quoted ${num(p.lo)} to ${num(p.hi)}%, ${p.n} reading${p.n > 1 ? "s" : ""}" tabindex="0" x="${x(t[i]) - Math.min(30, (W - L - R) / wk.length / 2)}" y="${T}" width="${Math.min(60, (W - L - R) / wk.length)}" height="${H - T - B}" fill="transparent"/>`).join("")}
      </svg><div class="tip"></div><div class="meta" style="margin:2px 0 0">Dot: median of the week. Bar: lowest to highest level quoted.</div></div>`;
  }

  function hover(el) {
    el.querySelectorAll(".viz").forEach((v) => {
      const tip = v.querySelector(".tip");
      v.querySelectorAll("[data-tip]").forEach((r) => {
        const show = () => {
          tip.textContent = r.dataset.tip; tip.style.display = "block";
          const a = r.getBoundingClientRect(), b = v.getBoundingClientRect();
          tip.style.left = Math.max(0, Math.min(b.width - tip.offsetWidth, a.left - b.left + a.width / 2 - tip.offsetWidth / 2)) + "px"; tip.style.top = "0px";
        };
        r.onpointerenter = r.onfocus = r.onclick = show;
        r.onpointerleave = r.onblur = () => (tip.style.display = "none");
      });
    });
  }

  // ------------------------------------------------------------ Land price tables and K
  async function landTab(el) {
    const d = await get("/api/land");
    const today = localDate(Date.now());
    const inForce = (docs) => docs.filter((x) => x.from <= today).sort((a, b) => (a.from < b.from ? 1 : -1))[0];
    const state = (docs, x) => (x.from > today ? "Not yet in force" : x === inForce(docs) ? "In force" : "Earlier");
    const news = (p, about) => d.items.filter((a) => a.provinces.split(",").some((n) => p.covers.includes(n)) && (!about || a.about === about));
    const line = (a) => `<li style="margin:3px 0">${a.official ? '<span class="off">🏛 Official</span> ' : ""}${a.draft ? '<span class="relb">Proposal</span> ' : ""}${link(a)} <span class="meta">${esc(a.source)} · ${day(a.published)}</span></li>`;
    const docs = (title, list) => `<h4 style="margin:10px 0 2px">${title}</h4>${list.map((x) => `<div style="margin:4px 0"><a href="${esc(x.url)}" target="_blank" rel="noopener"><b>${esc(x.no)}</b></a> <span class="${state(list, x) === "In force" ? "off" : "relb"}">${state(list, x)}</span> <span class="meta">from ${day(x.from)}</span><div style="font-size:13px">${esc(x.what)}</div></div>`).join("")}`;
    const known = new Set(d.provinces.flatMap((p) => p.covers));
    const rest = d.items.filter((a) => !a.provinces.split(",").some((n) => known.has(n)));
    el.innerHTML = `<div class="row" style="justify-content:space-between"><p class="meta" style="margin:0;flex:1">Land price table and coefficient (K) for each priority province. Documents checked by hand on ${day(d.checked)}. Newer official documents found since then are flagged. Open the document before using a figure.</p><button id="ldX">Export to Excel</button></div>
      <div style="height:8px"></div>
      ${d.provinces.map((p) => {
        const list = news(p), fresh = list.filter((a) => a.official && localDate(a.published) > d.checked);
        return `<div class="card"><h3 style="margin:0">${esc(p.name)}${p.covers.length > 1 ? ` <span class="meta">also covers ${p.covers.slice(1).map(esc).join(", ")}</span>` : ""}</h3>
          ${fresh.length ? `<div class="notice"><b>Newer official document, check whether it changes the ones below:</b><ul style="margin:4px 0;padding-left:18px">${fresh.map(line).join("")}</ul></div>` : ""}
          ${docs("Land price table", p.table)}${docs("Coefficient K", p.k)}
          ${list.length ? `<details style="margin:8px 0 0;padding:6px 10px"><summary>In the news (${list.length})</summary><ul style="padding-left:18px;margin:4px 0">${list.slice(0, 15).map(line).join("")}</ul></details>` : ""}</div>`; }).join("")}
      ${rest.length ? `<details><summary>Nationwide and other provinces (${rest.length})</summary><ul style="padding-left:18px;margin:4px 0">${rest.slice(0, 40).map(line).join("")}</ul></details>` : ""}`;
    $("ldX").onclick = () => window.xlsxDownload(`land-prices-${today}.xlsx`, [
      { name: "Documents", cols: [["Province", 14], ["Covers", 30], ["Kind", 18], ["Document", 20], ["Effective from", 13, "d"], ["Status", 16], ["What it says", 80], ["Checked on", 12, "d"], ["Link", 50, "link"]].map(([h, w, t]) => ({ h, w, t })),
        rows: d.provinces.flatMap((p) => [["Land price table", p.table], ["Coefficient K", p.k]].flatMap(([kind, list]) => list.map((x) => [p.name, p.covers.join(", "), kind, x.no, x.from, state(list, x), x.what, d.checked, x.url]))) },
      { name: "News and gazettes", cols: [["Date", 11, "d"], ["Province", 18], ["About", 18], ["Official", 9], ["Proposal", 9], ["Document cited", 20], ["Title", 70], ["Source", 18], ["Link", 50, "link"]].map(([h, w, t]) => ({ h, w, t })),
        rows: d.items.map((a) => [localDate(a.published), a.provinces, a.about === "k" ? "Coefficient K" : "Land price table", a.official ? "yes" : "", a.draft ? "yes" : "", a.doc_no, a.title, a.source, a.url]) }]);
  }

  window.EXTRA_TABS = Object.assign(window.EXTRA_TABS || {}, { prices: pricesTab, rates: ratesTab, land: landTab });
})();
