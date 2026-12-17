"""Self-contained HTML for the leadership staffing dashboard.

One file, no network: the data is embedded as JSON, the charts are inline SVG,
and nothing loads from outside the page, so it opens offline and survives being
emailed. ``build_html`` takes the dict from
``leadership_dashboard.load_dashboard_data`` and returns the standalone page;
``build_parts`` returns the same page as style, markup and script so the app can
place it inside its own layout (every rule is scoped under ``.ld``, so it cannot
restyle the app around it).
"""

from __future__ import annotations

import json
from datetime import datetime

_CSS = r""".ld { --navy: #0f2742; --bg: #f4f6f8; --card: #ffffff; --ink: #1c2530; --muted: #5b6673;
  --line: #dde2e8; --series-1: #257de0; --series-2: #f47230;
  --ok: #1d7a3c; --watch: #946200; --act: #b3261e;
  font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--bg); color: var(--ink); line-height: 1.45; }
.ld.embedded { --navy: #052c47; --series-1: #2a4492; --bg: transparent; }
.ld *, .ld *::before, .ld *::after { box-sizing: border-box; margin: 0; padding: 0; }
.ld .wrap { max-width: 1280px; margin: 0 auto; padding: 16px; }
.ld.embedded .kpis { grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); }
.ld.embedded .wrap { padding: 0; max-width: none; }
.ld header { background: var(--navy); color: #fff; border-radius: 8px; padding: 18px 22px; margin-bottom: 14px; }
.ld header h1 { font-size: 20px; font-weight: 650; }
.ld header p { font-size: 13px; opacity: .85; margin-top: 2px; }
.ld.embedded header { background: #fff; color: var(--ink); border: 1px solid var(--line); box-shadow: 0 1px 3px rgba(0,0,0,.08); padding: 14px 18px; }
.ld.embedded header h1 { display: none; }
.ld.embedded header p { opacity: 1; color: var(--muted); margin: 0; }
.ld .filters { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 14px; align-items: end; }
.ld .filters label { display: block; font-size: 11px; text-transform: uppercase; letter-spacing: .5px; opacity: .8; margin-bottom: 3px; }
.ld.embedded .filters label { opacity: 1; color: var(--muted); font-weight: 600; }
.ld .filters select, .ld .filters input { padding: 6px 8px; border-radius: 5px; border: 1px solid #5c7391; background: #fff; color: var(--ink); font-size: 13px; width: auto; }
.ld.embedded .filters select, .ld.embedded .filters input { border-color: #c9d0d8; }
.ld .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin-bottom: 14px; }
.ld .kpi { background: var(--card); border-radius: 8px; padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); border-top: 4px solid var(--line); }
.ld .kpi.ok { border-top-color: var(--ok); } .ld .kpi.watch { border-top-color: var(--watch); } .ld .kpi.act { border-top-color: var(--act); }
.ld .kpi h2 { font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .4px; color: var(--muted); }
.ld .kpi .big { font-size: 26px; font-weight: 700; margin: 4px 0 2px; }
.ld .kpi .sub { font-size: 12.5px; color: var(--muted); }
.ld .kpi .tag { display: inline-block; font-size: 11.5px; font-weight: 700; margin-top: 6px; }
.ld .kpi .tag.ok { color: var(--ok); } .ld .kpi .tag.watch { color: var(--watch); } .ld .kpi .tag.act { color: var(--act); }
.ld .kpi .scope { font-size: 11px; color: var(--muted); font-style: italic; }
.ld section.panel { background: var(--card); border-radius: 8px; padding: 16px 18px; box-shadow: 0 1px 3px rgba(0,0,0,.08); margin-bottom: 14px; }
.ld section.panel h2 { font-size: 15px; margin-bottom: 8px; }
.ld h3 { font-size: 13.5px; font-weight: 650; }
.ld .sub2 { font-size: 12px; color: var(--muted); margin-bottom: 4px; }
.ld .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 18px; }
.ld .grid3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 18px; }
.ld .legend { display: flex; gap: 18px; font-size: 12.5px; margin-bottom: 6px; color: var(--ink); }
.ld .legend i { display: inline-block; width: 12px; height: 12px; border-radius: 2px; margin-right: 6px; vertical-align: -1px; }
.ld .legend i.dash { height: 0; border-top: 2px dashed var(--muted); width: 18px; border-radius: 0; }
.ld svg text { font-family: inherit; fill: var(--ink); }
.ld .s1 { fill: var(--series-1); }
.ld .s2 { fill: var(--series-2); }
.ld .line { fill: none; stroke: var(--series-1); }
.ld .halo { paint-order: stroke; stroke: #fff; stroke-width: 4px; stroke-linejoin: round; }
.ld .two { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; margin-bottom: 14px; }
.ld table { width: 100%; border-collapse: collapse; font-size: 13px; background: transparent; }
.ld th { text-align: left; font-size: 11.5px; text-transform: uppercase; letter-spacing: .4px; color: var(--muted); border-bottom: 2px solid var(--line); padding: 7px 8px; white-space: nowrap; background: transparent; }
.ld td { padding: 7px 8px; border-bottom: 1px solid #eef1f4; vertical-align: top; background: transparent; }
.ld td.n, .ld th.n { text-align: right; font-variant-numeric: tabular-nums; }
.ld tr.total td { font-weight: 700; border-top: 2px solid var(--line); }
.ld .scroll { max-height: 440px; overflow: auto; }
.ld details > summary { cursor: pointer; list-style: revert; }
.ld details > summary h2 { display: inline; margin: 0; }
.ld details label { display: block; margin: 10px 0 8px; }
.ld .note { font-size: 12.5px; color: var(--muted); margin-top: 6px; }
.ld ul.notes { margin-left: 18px; font-size: 13px; }
.ld ul.notes li { margin-bottom: 6px; }
.ld .bar { cursor: default; }
.ld .bar:hover rect, .ld .bar:hover circle { opacity: .85; }
.ld footer { font-size: 12px; color: var(--muted); padding: 6px 2px 20px; }
#tip { position: fixed; pointer-events: none; background: #1c2530; color: #fff; padding: 6px 9px; border-radius: 5px; font-size: 12px; display: none; z-index: 2000; max-width: 260px; }
@media print { .ld { background: #fff; } .ld .filters { display: none; } .ld section.panel, .ld .kpi { box-shadow: none; border: 1px solid var(--line); break-inside: avoid; } .ld .scroll { max-height: none; overflow: visible; } }
"""

_BODY = r"""<div class="wrap">
<header>
  <h1>Clinical Staffing Dashboard</h1>
  <p>Vehicle shifts planned and in service, counted day by day from the saved schedule. Plan: 12 vehicle shifts a day (8 day, 4 night).</p>
  <div class="filters">
    <div><label for="f-from">From</label><input type="date" id="f-from"></div>
    <div><label for="f-to">To</label><input type="date" id="f-to"></div>
    <div><label for="f-base">Base</label><select id="f-base"></select></div>
    <div><label for="f-shift">Shift</label><select id="f-shift"><option value="All">Day and night</option><option value="D">Day only</option><option value="N">Night only</option></select></div>
  </div>
</header>

<div class="kpis" id="kpis"></div>

<section class="panel">
  <h2>Weekly vehicle shifts in service, as a share of plan</h2>
  <div class="legend">
    <span><i style="background:var(--series-1)"></i>Planned vehicles in service</span>
    <span><i style="background:var(--series-2)"></i>Extra vehicles above the daily plan</span>
    <span><i class="dash"></i>Plan (100%)</span>
  </div>
  <div id="chart"></div>
  <p class="note" id="chart-note"></p>
</section>

<section class="panel" id="kpi-card">
  <h2>Weekly trends against target</h2>
  <div class="grid2" id="trends"></div>
  <p class="note">Same figures as the weekly and monthly reports. These are whole-week figures, so the shift filter does not apply.</p>
</section>

<section class="panel" id="ots-card">
  <h2>Overtime spend</h2>
  <div class="kpis" id="ots-kpis"></div>
  <div class="legend" id="ots-legend"></div>
  <div id="ots-chart"></div>
  <p class="note" id="ots-note"></p>
</section>

<section class="panel" id="base-card">
  <h2>Coverage by base</h2>
  <div class="grid2" id="base-panels"></div>
  <p class="note">Rotor wing availability is over each base's plan, with aircraft out of service taken off the plan. Ground is a system target, so each base shows its share of the ground shifts staffed. Whole-week figures, so the shift filter does not apply.</p>
</section>

<section class="panel" id="people-card">
  <h2>Exceptions, role fill and training</h2>
  <div class="grid3" id="people-panels"></div>
  <p class="note" id="people-note"></p>
</section>

<section class="panel">
  <h2>Weekly detail</h2>
  <div class="scroll"><table id="weekly"></table></div>
</section>

<div class="two">
  <section class="panel"><h2>Which seat was open</h2><div id="seats"></div></section>
  <section class="panel"><h2>Overtime shifts used</h2><div id="ot"></div></section>
</div>

<section class="panel">
  <details id="daily-wrap">
    <summary><h2>Daily detail</h2> <span class="note" id="daily-count"></span></summary>
    <label class="note"><input type="checkbox" id="only-notable" checked> Only days with an open vehicle, an extra vehicle, or a vehicle out of service</label>
    <div class="scroll"><table id="daily"></table></div>
  </details>
</section>

<section class="panel">
  <h2>Data notes and limits</h2>
  <ul class="notes" id="notes"></ul>
</section>
<footer id="foot"></footer>
</div>
"""

_SCRIPT = r"""
const DATA = __PAYLOAD__;
const GENERATED = "__GENERATED__";
const $ = (id) => document.getElementById(id);
const nf = (n) => Number(n).toLocaleString("en-US");
const pc = (v) => (v * 100).toFixed(1) + "%";
const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const label = (iso) => { const d = new Date(iso + "T12:00:00"); return DOW[d.getDay()] + " " + (d.getMonth() + 1) + "/" + String(d.getDate()).padStart(2, "0"); };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const state = { from: "", to: "", base: "All", shift: "All" };

function shifts() { return state.shift === "All" ? ["D", "N"] : [state.shift]; }
function rangeDays() { return DATA.days.filter((d) => d.d >= state.from && d.d <= state.to); }
function sx(d, s) { return d.x[s === "D" ? 0 : 1]; }
function status(metric, value) {
  // Targets are for day and night combined, so they are not applied to one shift.
  if (state.shift !== "All") return null;
  const t = DATA.thresholds[metric];
  if (!t || t.green == null) return null;
  if (value >= t.green) return ["On target", "ok"];
  if (value >= t.yellow) return ["Monitor", "watch"];
  return ["Action needed", "act"];
}
function tile(title, big, sub, st, scope) {
  const cls = st ? st[1] : "";
  return '<div class="kpi ' + cls + '"><h2>' + esc(title) + '</h2><div class="big">' + big + '</div><div class="sub">' + sub + "</div>" +
    (st ? '<span class="tag ' + st[1] + '">' + st[0] + "</span>" : "") +
    (scope ? '<div class="scope">' + scope + "</div>" : "") + "</div>";
}

function renderKpis(days) {
  const baseOn = state.base !== "All";
  const sys = { plan: 0, ins: 0, extra: 0 }, gr = { plan: 0, ins: 0, extra: 0 }, rw = { plan: 0, ins: 0 };
  let oos = 0, dayAt = 0, dayOne = 0, dayTwo = 0, dayDays = 0, nightFull = 0, nights = 0;
  days.forEach((d) => {
    shifts().forEach((s) => {
      sys.plan += d[s][0]; sys.ins += d[s][1]; sys.extra += sx(d, s);
      gr.plan += d.gr[s][0]; gr.ins += d.gr[s][1]; gr.extra += sx(d, s);
      Object.keys(d.rw).forEach((b) => {
        if (baseOn && b !== state.base) return;
        rw.plan += d.rw[b][s][0]; rw.ins += d.rw[b][s][1];
      });
    });
    d.oos.forEach((o) => {
      if (baseOn && o.b !== state.base) return;
      if (state.shift !== "All" && o.s !== state.shift) return;
      oos += 1;
    });
    if (d.D[0] > 0) {
      dayDays += 1;
      if (d.D[1] >= d.D[0]) dayAt += 1; else if (d.D[1] === d.D[0] - 1) dayOne += 1; else dayTwo += 1;
    }
    if (d.N[0] > 0) { nights += 1; if (d.N[1] >= d.N[0]) nightFull += 1; }
  });
  const shiftNote = state.shift === "All" ? "" : (state.shift === "D" ? "Day" : "Night") + " only. Targets are for day and night combined, so no status is shown.";
  const scope = [baseOn ? "System-wide, not filtered by base" : "", shiftNote].filter(Boolean).join(" ");
  const sysPct = sys.plan ? sys.ins / sys.plan : 0, rwPct = rw.plan ? rw.ins / rw.plan : 0, grPct = gr.plan ? gr.ins / gr.plan : 0;
  const html = [
    tile("Vehicle shifts in service", pc(sysPct), nf(sys.ins) + " of " + nf(sys.plan) + " planned" + (sys.extra ? ", including " + nf(sys.extra) + " extra above the daily plan" : ""), status("Staffing Rate", sysPct), scope),
    tile("Rotor wing in service", pc(rwPct), nf(rw.ins) + " of " + nf(rw.plan) + " planned" + (baseOn ? " (" + esc(state.base) + ")" : ""), baseOn ? null : status("System RW Coverage %", rwPct), shiftNote),
    tile("Ground in service", pc(grPct), nf(gr.ins) + " of " + nf(gr.plan) + " planned (3 day, 1 night a day)" + (gr.extra ? ", including " + nf(gr.extra) + " extra" : ""), status("System GR Coverage %", grPct), scope || "Ground is counted for the whole system"),
    state.shift === "N" ? "" : tile("Days with every day vehicle in service", nf(dayAt) + " of " + nf(dayDays), nf(dayOne) + " days one day vehicle short, " + nf(dayTwo) + " days two or more short", null, scope),
    state.shift === "D" ? "" : tile("Nights with every night vehicle in service", nf(nightFull) + " of " + nf(nights), "nights with all planned night vehicles in service", null, scope),
    tile("Out of service", nf(oos), "vehicle-days marked out of service, removed from the plan and not counted as open", null, ""),
  ];
  $("kpis").innerHTML = html.join("");
}

function weekRows(days) {
  const byWeek = {};
  days.forEach((d) => {
    const r = byWeek[d.w] || (byWeek[d.w] = { w: d.w, plan: 0, ins: 0, extra: 0, days: 0 });
    shifts().forEach((sh) => { r.plan += d[sh][0]; r.ins += d[sh][1]; r.extra += sx(d, sh); });
    r.days += 1;
  });
  const added = {}; DATA.weeks.forEach((w) => { added[w.w] = w.added; });
  return Object.values(byWeek).sort((a, b) => a.w.localeCompare(b.w)).map((r) => Object.assign(r, { added: added[r.w] || 0 }));
}

function renderChart(days) {
  const rows = weekRows(days);
  $("chart-note").textContent = "System-wide, all bases, " + (state.shift === "All" ? "day and night" : state.shift === "D" ? "day shift only" : "night shift only") + ". The table under the chart gives the same figures.";
  if (!rows.length) { $("chart").innerHTML = "<p class='note'>No weeks in this date range.</p>"; return; }
  const W = 900, H = 300, L = 46, R = 12, T = 22, B = 34;
  const top = Math.max(110, Math.ceil(Math.max(...rows.map((r) => (r.ins / r.plan) * 100)) / 10) * 10 + 10);
  const x = (i) => L + ((W - L - R) / rows.length) * i;
  const bw = Math.min(54, ((W - L - R) / rows.length) * 0.62);
  const y = (v) => T + (H - T - B) * (1 - v / top);
  let svg = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="Weekly vehicle shifts in service as a percent of plan">';
  for (let v = 0; v <= top; v += 20) {
    svg += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="#e6eaee"/>' +
      '<text x="' + (L - 6) + '" y="' + (y(v) + 4) + '" font-size="11" text-anchor="end" fill="#5b6673">' + v + "%</text>";
  }
  svg += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y(100) + '" y2="' + y(100) + '" stroke="#5b6673" stroke-width="1.5" stroke-dasharray="6 4"/>';
  rows.forEach((r, i) => {
    const covered = ((r.ins - r.extra) / r.plan) * 100, extra = (r.extra / r.plan) * 100;
    const cx = x(i) + ((W - L - R) / rows.length - bw) / 2;
    // Keep the value label clear of the dashed plan line: a label that would sit on it moves just above it.
    let ly = y(covered + extra) - 5;
    if (ly > y(100) - 8 && ly < y(100) + 14) ly = y(100) - 8;
    const tip = esc("Week of " + r.w + "|" + pc(r.ins / r.plan) + " in service (" + r.ins + " of " + r.plan + ")|" + r.extra + " extra above the daily plan");
    svg += '<g class="bar" data-tip="' + tip + '">' +
      '<rect x="' + cx + '" y="' + y(covered) + '" width="' + bw + '" height="' + (y(0) - y(covered)) + '" rx="3" class="s1"/>' +
      (extra > 0 ? '<rect x="' + cx + '" y="' + y(covered + extra) + '" width="' + bw + '" height="' + (y(covered) - y(covered + extra) - 2) + '" rx="3" class="s2"/>' : "") +
      '<rect x="' + cx + '" y="' + T + '" width="' + bw + '" height="' + (H - T - B) + '" fill="transparent"/></g>' +
      '<text x="' + (cx + bw / 2) + '" y="' + ly + '" class="halo" font-size="11" font-weight="600" text-anchor="middle">' + ((r.ins / r.plan) * 100).toFixed(1) + "%</text>" +
      '<text x="' + (cx + bw / 2) + '" y="' + (H - 12) + '" font-size="11" text-anchor="middle" fill="#5b6673">' + r.w.slice(5).replace("-", "/") + "</text>";
  });
  svg += "</svg>";
  $("chart").innerHTML = svg;
}

function bindTips() {
  document.querySelectorAll(".ld .bar").forEach((g) => {
    g.onmousemove = (e) => {
      const t = $("tip"); const p = g.getAttribute("data-tip").split("|");
      t.innerHTML = "<b>" + p[0] + "</b><br>" + p.slice(1).join("<br>");
      t.style.display = "block"; t.style.left = e.clientX + 14 + "px"; t.style.top = e.clientY + 14 + "px";
    };
    g.onmouseleave = () => { $("tip").style.display = "none"; };
  });
}

// ---- Points from the KPI dashboard: weekly OT and exception trends, coverage by base ----
function kpiWeeks() {
  return DATA.kpis ? DATA.kpis.weeks.filter((k) => k.w >= state.from && k.w <= state.to) : [];
}

function lineChart(title, sub, pts, target) {
  const W = 420, H = 200, L = 40, R = 44, T = 16, B = 28;
  const vals = pts.map((p) => p.v);
  const top = Math.ceil(Math.max(10, Math.ceil((Math.max(...vals) + 2) / 2) * 2) / 4) * 4;
  const x = (i) => L + (pts.length > 1 ? ((W - L - R) * i) / (pts.length - 1) : (W - L - R) / 2);
  const y = (v) => T + (H - T - B) * (1 - v / top);
  let svg = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="' + esc(title) + '">';
  for (let i = 0; i <= 4; i++) {
    const v = (top / 4) * i;
    svg += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="#e6eaee"/><text x="' + (L - 6) + '" y="' + (y(v) + 4) + '" font-size="10.5" text-anchor="end" fill="#5b6673">' + v + "%</text>";
  }
  if (target != null && target * 100 <= top) {
    svg += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y(target * 100) + '" y2="' + y(target * 100) + '" stroke="#5b6673" stroke-width="1.3" stroke-dasharray="5 4"/>';
  }
  svg += '<polyline fill="none" class="line s1" stroke-width="2.2" points="' + pts.map((p, i) => x(i) + "," + y(p.v)).join(" ") + '"/>';
  const every = Math.max(1, Math.ceil(pts.length / 6));
  pts.forEach((p, i) => {
    svg += '<g class="bar" data-tip="' + esc("Week of " + p.w + "|" + p.v.toFixed(1) + "%") + '"><circle cx="' + x(i) + '" cy="' + y(p.v) + '" r="3.6" class="s1"/><circle cx="' + x(i) + '" cy="' + y(p.v) + '" r="11" fill="transparent"/></g>';
    if (i % every === 0 || i === pts.length - 1) svg += '<text x="' + x(i) + '" y="' + (H - 9) + '" font-size="10.5" text-anchor="middle" fill="#5b6673">' + p.w.slice(5).replace("-", "/") + "</text>";
  });
  const last = pts[pts.length - 1];
  svg += '<text class="halo" x="' + (x(pts.length - 1) + 6) + '" y="' + (y(last.v) + 4) + '" font-size="11" font-weight="700">' + last.v.toFixed(1) + "%</text></svg>";
  return "<div><h3>" + esc(title) + '</h3><div class="sub2">' + esc(sub) + "</div>" + svg + "</div>";
}

function renderTrends() {
  const card = $("kpi-card"), ks = kpiWeeks();
  if (!ks.length) { card.style.display = "none"; return; }
  card.style.display = "";
  const tg = DATA.kpis.targets || {};
  const sub = (name, op) => (tg[name] != null ? "target " + op + " " + Math.round(tg[name] * 100) + "%" : "no target set");
  const fy = DATA.kpis.fy || [], cur = fy[fy.length - 1];
  // Averages for the weeks in range, then each fiscal year (the newest is to date).
  const avgLine = (key) => {
    const rng = ks.reduce((a, k) => a + k[key], 0) / ks.length;
    const yrs = fy.slice(-2).reverse().map((f, i) => "FY" + f.fy + (i === 0 && f === cur ? " to date " : " ") + (f[key] * 100).toFixed(1) + "% (" + f.weeks + " wks)");
    return "Average: " + (rng * 100).toFixed(1) + "% in range" + (yrs.length ? " \u00b7 " + yrs.join(" \u00b7 ") : "");
  };
  const withAvg = (html, key) => html.replace("</div><svg", "</div><div class='sub2'>" + esc(avgLine(key)) + "</div><svg");
  $("trends").innerHTML =
    withAvg(lineChart("OT dependency", sub("OT Dependency", "\u2264"), ks.map((k) => ({ w: k.w, v: k.ot * 100 })), tg["OT Dependency"]), "ot") +
    withAvg(lineChart("Shift exception %", sub("Shift Exception %", "\u2264"), ks.map((k) => ({ w: k.w, v: k.exc * 100 })), tg["Shift Exception %"]), "exc");
}

function money(n) { return "$" + nf(Math.round(n)); }
function renderOtSpend() {
  const card = $("ots-card"), o = DATA.ot;
  if (!o) { card.style.display = "none"; return; }
  card.style.display = "";
  const cls = { "On target": "ok", "Monitor": "watch", "Action needed": "act" };
  const arrow = { up: "▲ up", down: "▼ down", flat: "▶ flat" };
  const scope = o.fy_name + " to date, through pay date " + o.pay_dates[o.pay_dates.length - 1] + ". Not affected by the date filters.";
  let tiles = tile("All roles, all overtime", money(o.total), "latest pay date " + money(o.last_total) + "; " + o.paid + " of " + o.total_count + " pay dates paid", null, scope);
  o.roles.forEach((r) => {
    let sub, st = null;
    if (r.has_budget) {
      sub = (r.basis === "extra" ? "extra shift " : "all overtime ") + money(r.actual) + " against " + money(r.budget_to_date) + " budget to date (" + (r.over_under >= 0 ? money(r.over_under) + " over" : money(-r.over_under) + " under") + ")<br>projected year end " + money(r.projected) + " of " + money(r.annual) + " budget";
      st = r.label_status ? [r.label_status, cls[r.label_status]] : null;
    } else {
      sub = "no budget set";
    }
    const dir = arrow[r.trend] ? "last 3 pay dates " + arrow[r.trend] + (r.trend_pct != null ? " " + Math.abs(r.trend_pct) + "%" : "") : "";
    tiles += tile(r.label, money(r.total_ot), sub, st, dir);
  });
  $("ots-kpis").innerHTML = tiles;
  const colors = ["var(--series-1)", "var(--series-2)", "#8a8896"];
  $("ots-legend").innerHTML = o.roles.map((r, i) => '<span><i style="background:' + colors[i] + '"></i>' + esc(r.label) + "</span>").join("");
  const W = 900, H = 260, L = 56, R = 12, T = 16, B = 30, n = o.pay_dates.length;
  const totals = o.pay_dates.map((_, i) => o.roles.reduce((a, r) => a + r.series[i], 0));
  const step = Math.ceil(Math.max(...totals) / 4 / 5000) * 5000 || 5000, top = step * 4;
  const slot = (W - L - R) / n, bw = Math.min(60, slot * 0.62);
  const y = (v) => T + (H - T - B) * (1 - v / top);
  let svg = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="Overtime paid per pay date by role">';
  for (let v = 0; v <= top; v += step) svg += '<line x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="#e6eaee"/><text x="' + (L - 6) + '" y="' + (y(v) + 4) + '" font-size="11" text-anchor="end" fill="#5b6673">$' + nf(v / 1000) + "k</text>";
  o.pay_dates.forEach((d, i) => {
    const cx = L + slot * i + (slot - bw) / 2;
    let acc = 0;
    const tip = esc("Pay date " + d + "|Total " + money(totals[i]) + "|" + o.roles.map((r) => r.label + " " + money(r.series[i])).join(", "));
    svg += '<g class="bar" data-tip="' + tip + '">';
    o.roles.forEach((r, k) => {
      const v = r.series[i];
      svg += '<rect x="' + cx + '" y="' + y(acc + v) + '" width="' + bw + '" height="' + Math.max(0, y(acc) - y(acc + v)) + '" fill="' + colors[k] + '"/>';
      acc += v;
    });
    svg += '<rect x="' + cx + '" y="' + T + '" width="' + bw + '" height="' + (H - T - B) + '" fill="transparent"/></g>' +
      '<text x="' + (cx + bw / 2) + '" y="' + (y(acc) - 5) + '" class="halo" font-size="11" font-weight="600" text-anchor="middle">' + money(acc) + "</text>" +
      '<text x="' + (cx + bw / 2) + '" y="' + (H - 10) + '" font-size="11" text-anchor="middle" fill="#5b6673">' + d.slice(5).replace("-", "/") + "</text>";
  });
  $("ots-chart").innerHTML = svg + "</svg>";
  $("ots-note").textContent = "Dollars paid per pay date, all overtime (late call and extra shift together), by role. Budget status compares extra-shift pay only, as the budget does: On target is at or under budget to date, Monitor is up to 10% over, Action needed is more than 10% over. Fiscal year runs on pay dates, October 1 to September 30. Role level only.";
}

function renderBases() {
  const card = $("base-card"), ks = kpiWeeks();
  if (!ks.length) { card.style.display = "none"; return; }
  card.style.display = "";
  const bases = DATA.bases.filter((b) => state.base === "All" || b === state.base);
  const acc = {}; let grAll = 0;
  DATA.bases.forEach((b) => { acc[b] = { rw: 0, plan: 0, gr: 0 }; });
  ks.forEach((k) => Object.keys(k.b).forEach((b) => {
    if (!acc[b]) return;
    acc[b].rw += k.b[b][0]; acc[b].plan += k.b[b][1]; acc[b].gr += k.b[b][2]; grAll += k.b[b][2];
  }));
  const target = DATA.kpis.targets ? DATA.kpis.targets["System RW Coverage %"] : null;
  const rows = (items, tline) => {
    const W = 420, L = 92, R = 56, rowH = 30, T = 8, H = T + rowH * items.length + 6;
    const xs = (v) => L + ((W - L - R) * v) / 100;
    let svg = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img">';
    if (tline != null) svg += '<line x1="' + xs(tline * 100) + '" x2="' + xs(tline * 100) + '" y1="' + T + '" y2="' + (H - 6) + '" stroke="#5b6673" stroke-width="1.3" stroke-dasharray="5 4"/>';
    items.forEach((it, i) => {
      const yy = T + rowH * i;
      svg += '<text x="' + (L - 8) + '" y="' + (yy + 17) + '" font-size="12" text-anchor="end">' + esc(it.b) + "</text>";
      if (it.v == null) { svg += '<text x="' + L + '" y="' + (yy + 17) + '" font-size="12" fill="#5b6673">n/a</text>'; return; }
      svg += '<g class="bar" data-tip="' + esc(it.b + "|" + it.tip) + '"><rect x="' + L + '" y="' + (yy + 5) + '" width="' + Math.max(1, xs(Math.min(it.v, 100)) - L) + '" height="16" rx="3" class="s1"/><rect x="' + L + '" y="' + yy + '" width="' + (W - L - R) + '" height="' + rowH + '" fill="transparent"/></g>' +
        '<text x="' + (xs(Math.min(it.v, 100)) + 6) + '" y="' + (yy + 18) + '" class="halo" font-size="12" font-weight="600">' + it.v.toFixed(1) + "%</text>";
    });
    return svg + "</svg>";
  };
  const rw = bases.map((b) => ({ b, v: acc[b].plan ? (acc[b].rw / acc[b].plan) * 100 : null, tip: acc[b].rw + " of " + acc[b].plan + " planned aircraft shifts" }));
  const gr = bases.map((b) => ({ b, v: grAll && acc[b].gr ? (acc[b].gr / grAll) * 100 : null, tip: acc[b].gr + " of " + grAll + " ground shifts staffed" }));
  $("base-panels").innerHTML =
    "<div><h3>Rotor wing availability</h3><div class='sub2'>" + (target != null ? "target \u2265 " + Math.round(target * 100) + "%" : "no target set") + "</div>" + rows(rw, target) + "</div>" +
    "<div><h3>Ground share of staffed shifts</h3><div class='sub2'>each base's share, not graded against a target</div>" + rows(gr, null) + "</div>";
}

function hbars(items, fmt) {
  const W = 420, L = 92, R = 100, rowH = 30, T = 4, H = T + rowH * items.length + 4;
  const max = Math.max(1, ...items.map((i) => i.v || 0));
  const xs = (v) => L + ((W - L - R) * v) / max;
  let svg = '<svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img">';
  items.forEach((it, i) => {
    const yy = T + rowH * i;
    svg += '<text x="' + (L - 8) + '" y="' + (yy + 17) + '" font-size="12" text-anchor="end">' + esc(it.b) + "</text>";
    if (it.v == null) { svg += '<text x="' + L + '" y="' + (yy + 17) + '" font-size="12" fill="#5b6673">n/a</text>'; return; }
    svg += '<g class="bar" data-tip="' + esc(it.b + "|" + it.tip) + '"><rect x="' + L + '" y="' + (yy + 5) + '" width="' + Math.max(it.v ? 2 : 0, xs(it.v) - L) + '" height="16" rx="3" class="s1"/><rect x="' + L + '" y="' + yy + '" width="' + (W - L - R) + '" height="' + rowH + '" fill="transparent"/></g>' +
      '<text x="' + (xs(it.v) + 6) + '" y="' + (yy + 18) + '" class="halo" font-size="12" font-weight="600">' + fmt(it) + "</text>";
  });
  return svg + "</svg>";
}

function renderPeople() {
  const card = $("people-card"), ks = kpiWeeks();
  if (!ks.length) { card.style.display = "none"; return; }
  card.style.display = "";
  const ROLES = ["RN", "Medic", "EMT"], cap = DATA.kpis.capacity;
  // Exceptions by type.
  const types = ["AT", "LT", "SICK", "LOA", "JURY", "BREV"], lv = {};
  types.forEach((t) => { lv[t] = 0; });
  ks.forEach((k) => types.forEach((t) => { lv[t] += k.lv[t]; }));
  const lvTotal = types.reduce((a, t) => a + lv[t], 0);
  const seats = DATA.kpis.seat_shifts * ks.length;
  const exc = hbars(types.map((t) => ({ b: t, v: lv[t], tip: lv[t] + " shifts, " + (lvTotal ? pc(lv[t] / lvTotal) : "0.0%") + " of exceptions" })), (it) => it.v + (lvTotal ? " (" + pc(it.v / lvTotal) + ")" : ""));
  // Role fill, over weeks that have person detail.
  const det = ks.filter((k) => k.rf);
  const fill = ROLES.map((r, i) => {
    if (!det.length) return { b: r, v: null };
    const worked = det.reduce((a, k) => a + k.rf[i], 0), capac = cap[i] * det.length, ot = det.reduce((a, k) => a + k.otr[i], 0);
    return { b: r, v: (worked / capac) * 100, tip: worked + " of " + capac + " seat-shifts worked, " + ot + " on overtime" };
  });
  const fillSvg = hbars(fill, (it) => it.v.toFixed(1) + "%");
  // Training by code, over weeks that have person detail.
  const tdet = ks.filter((k) => k.trn), codes = {};
  tdet.forEach((k) => Object.keys(k.trn).forEach((c) => {
    if (!codes[c]) codes[c] = [0, 0, 0];
    k.trn[c].forEach((n, i) => { codes[c][i] += n; });
  }));
  const names = Object.keys(codes).sort((a, b) => codes[b].reduce((x, y) => x + y, 0) - codes[a].reduce((x, y) => x + y, 0) || a.localeCompare(b));
  const colTot = [0, 1, 2].map((i) => names.reduce((a, c) => a + codes[c][i], 0));
  const grand = colTot.reduce((a, b) => a + b, 0);
  const trRows = !tdet.length ? '<tr><td colspan="5">n/a, no person-level detail</td></tr>'
    : !names.length ? '<tr><td colspan="5">No training in this range</td></tr>'
    : names.map((c) => "<tr><td>" + esc(c) + "</td>" + codes[c].map((n) => '<td class="n">' + n + "</td>").join("") + '<td class="n">' + codes[c].reduce((a, b) => a + b, 0) + "</td></tr>").join("") +
      '<tr class="total"><td>Total</td>' + colTot.map((n) => '<td class="n">' + n + "</td>").join("") + '<td class="n">' + grand + "</td></tr>";
  $("people-panels").innerHTML =
    "<div><h3>Shift exceptions by type</h3><div class='sub2'>" + lvTotal + " of " + seats + " seat-shifts (" + pc(lvTotal / seats) + ")</div>" + exc + "</div>" +
    "<div><h3>Fill rate by role</h3><div class='sub2'>seat-shifts worked over the weekly plan</div>" + fillSvg + "</div>" +
    "<div><h3>Training by type</h3><div class='sub2'>" + (tdet.length ? grand + " people-days in range" : "no person-level detail") + '</div><div class="scroll"><table><tr><th>Code</th><th class="n">RN</th><th class="n">Medic</th><th class="n">EMT</th><th class="n">All</th></tr>' + trRows + "</table></div></div>";
  const skipped = ks.length - Math.min(det.length, tdet.length);
  $("people-note").textContent = "Whole-week figures for all bases, so the base and shift filters do not apply. Exceptions are AT, LT, sick, leave of absence (including PFML), jury and bereavement. Role fill and training come from the person-level schedule" + (skipped ? ", so " + skipped + " week" + (skipped > 1 ? "s" : "") + " without it " + (skipped > 1 ? "are" : "is") + " left out" : "") + ". Training is every training code on the schedule, counted as people-days (one person on one date), including codes added in Settings (spelling variants can be combined under Settings, Training groups); EDU is paid class time and is grouped as one code, not counted as an absence. Managers are not included.";
}

function renderWeekly(days) {
  const rows = weekRows(days);
  let html = '<tr><th>Week of</th><th class="n">Planned</th><th class="n">In service</th><th class="n">% of plan</th><th class="n">Extra above plan</th><th class="n">Added after import</th></tr>';
  let tp = 0, ti = 0, te = 0, ta = 0;
  rows.forEach((r) => {
    tp += r.plan; ti += r.ins; te += r.extra; ta += r.added;
    const added = state.shift === "All" ? nf(r.added) : "n/a";
    html += "<tr><td>" + r.w + (r.days < 7 ? " (" + r.days + " days)" : "") + '</td><td class="n">' + nf(r.plan) + '</td><td class="n">' + nf(r.ins) + '</td><td class="n">' + pc(r.ins / r.plan) + '</td><td class="n">' + nf(r.extra) + '</td><td class="n">' + added + "</td></tr>";
  });
  if (rows.length) html += '<tr class="total"><td>Total</td><td class="n">' + nf(tp) + '</td><td class="n">' + nf(ti) + '</td><td class="n">' + pc(ti / tp) + '</td><td class="n">' + nf(te) + '</td><td class="n">' + (state.shift === "All" ? nf(ta) : "n/a") + "</td></tr>";
  $("weekly").innerHTML = html;
}

function renderSeats(days) {
  const seats = ["Nurse", "Paramedic", "Pilot", "EMT"];
  const c = {}; seats.forEach((s) => { c[s] = { RW: 0, GR: 0 }; });
  let vehicles = 0;
  days.forEach((d) => d.short.forEach((o) => {
    if (state.base !== "All" && o.b !== state.base) return;
    if (state.shift !== "All" && o.s !== state.shift) return;
    vehicles += 1; o.m.forEach((m) => { c[m][o.t] += 1; });
  }));
  let html = '<table><tr><th>Seat</th><th class="n">Rotor wing</th><th class="n">Ground</th><th class="n">Total</th></tr>';
  seats.forEach((s) => {
    const rwOk = s !== "EMT", grOk = s !== "Pilot";
    html += "<tr><td>" + s + '</td><td class="n">' + (rwOk ? c[s].RW : "n/a") + '</td><td class="n">' + (grOk ? c[s].GR : "n/a") + '</td><td class="n">' + (c[s].RW + c[s].GR) + "</td></tr>";
  });
  html += "</table><p class='note'>" + nf(vehicles) + " planned vehicle-shifts were not in service. A vehicle missing two seats counts under both. " +
    (state.base !== "All" ? "Ground is counted for the whole system, so it is left out when a base is chosen." : "") + "</p>";
  $("seats").innerHTML = html;
}

function renderOt(days) {
  const t = {}; DATA.bases.concat(["Other"]).forEach((b) => { t[b] = { D: 0, N: 0 }; });
  days.forEach((d) => Object.keys(d.ot).forEach((b) => {
    if (state.base !== "All" && b !== state.base) return;
    if (!t[b]) t[b] = { D: 0, N: 0 };
    t[b].D += d.ot[b].D; t[b].N += d.ot[b].N;
  }));
  const useD = state.shift !== "N", useN = state.shift !== "D";
  let html = '<table><tr><th>Base</th><th class="n">Day</th><th class="n">Night</th><th class="n">Total</th></tr>', gd = 0, gn = 0;
  Object.keys(t).forEach((b) => {
    const dd = useD ? t[b].D : 0, nn = useN ? t[b].N : 0;
    if (b === "Other" && dd + nn === 0) return;
    if (state.base !== "All" && b !== state.base) return;
    gd += dd; gn += nn;
    html += "<tr><td>" + esc(b) + '</td><td class="n">' + dd + '</td><td class="n">' + nn + '</td><td class="n">' + (dd + nn) + "</td></tr>";
  });
  html += '<tr class="total"><td>Total</td><td class="n">' + gd + '</td><td class="n">' + gn + '</td><td class="n">' + (gd + gn) + "</td></tr></table>" +
    "<p class='note'>Each scheduled shift is counted once, from the overtime mark on the schedule. Overtime arranged after the import and pilot overtime are not on the schedule.</p>";
  $("ot").innerHTML = html;
}

function renderDaily(days) {
  const cell = (a) => a[0] === 0 ? "n/a" : a[1] + " of " + a[0] + " (" + pc(a[1] / a[0]) + ")";
  let html = '<tr><th>Date</th><th>Day vehicles</th><th>Night vehicles</th><th class="n">Day and night</th><th class="n">Extra</th><th>Out of service</th><th>Open seats</th></tr>';
  const only = $("only-notable").checked;
  let shown = 0;
  days.forEach((d) => {
    const plan = d.D[0] + d.N[0], ins = d.D[1] + d.N[1];
    const extra = d.x[0] + d.x[1];
    const oosL = d.oos.filter((o) => state.base === "All" || o.b === state.base);
    const shortL = d.short.filter((o) => state.base === "All" || o.b === state.base);
    if (only && !oosL.length && !shortL.length && !(extra && state.base === "All")) return;
    shown += 1;
    const oos = oosL.map((o) => o.u).join(", ");
    const open = shortL.map((o) =>
      (o.t === "RW" ? o.b + " rotor wing" : "Ground") + " " + (o.s === "D" ? "day" : "night") + ": " + o.m.join(", ")).join("; ");
    html += "<tr><td>" + label(d.d) + "</td><td>" + cell(d.D) + "</td><td>" + cell(d.N) + '</td><td class="n">' + (plan ? ins + " of " + plan + " (" + pc(ins / plan) + ")" : "n/a") + '</td><td class="n">' + (extra ? "+" + extra : "0") + "</td><td>" + esc(oos) + "</td><td>" + esc(open) + "</td></tr>";
  });
  $("daily").innerHTML = html;
  $("daily-count").textContent = "(" + shown + " of " + days.length + " days shown)";
}

function renderNotes(days) {
  const n = DATA.notes, items = [];
  const weeks = weekRows(days).length;
  items.push("Weeks shown: " + weeks + " (from " + n.from_week + "). Earlier weeks were entered under older rules and are not included.");
  if (n.missing_weeks.length) items.push("Not in the database: week of " + n.missing_weeks.join(", ") + ". Totals leave it out.");
  if (n.no_detail_weeks.length) items.push("No schedule detail, left out: week of " + n.no_detail_weeks.join(", ") + ".");
  items.push("The plan is 12 vehicle shifts a day: 8 day (5 rotor wing, 3 ground) and 4 night (3 rotor wing, 1 ground). A vehicle is in service with a nurse, a paramedic, and a pilot (rotor wing) or an EMT (ground).");
  items.push("An aircraft marked out of service comes off the plan whether or not a crew is listed on it. It is never counted as open. A ground truck marked out of service comes off the plan only when it has no crew.");
  items.push("Each day is counted on its own. A fourth day truck with a full crew counts as in service and puts that day above 100%. It does not make up for a different day.");
  const added = DATA.weeks.reduce((a, w) => a + w.added, 0);
  if (added) items.push("Added after import: " + added + " vehicle-shifts in the stored weekly figures were entered after the schedule import. The day they apply to is not recorded, so they are not in the numbers above. The weekly report includes them, so its totals can read higher.");
  items.push("The weekly report caps staffing at 100% and lets an extra truck cover another day's open vehicle. This dashboard does not, so the two can differ in weeks with extra trucks.");
  n.plan_mismatch.forEach((m) => items.push("Week of " + m.w + ": " + m.marked + " aircraft-days are marked out of service, and the stored weekly plan removes " + m.stored + ". Worth a quick check of the marks for that week."));
  items.push("Open seats come from the schedule as imported. A blank cell means no one was scheduled, and no cause is recorded. Ground seats are counted for the system and are not assigned to a base.");
  items.push("Overtime comes from the overtime mark on each scheduled shift. Overtime arranged after the import and pilot overtime are not in the schedule.");
  items.push("This is a small window of weeks, so single-week swings should be read with care.");
  $("notes").innerHTML = items.map((t) => "<li>" + esc(t) + "</li>").join("");
  $("foot").textContent = "Schedule data copied " + n.snapshot + ". Page built " + GENERATED + ". Read-only view; nothing here changes the staffing database.";
}

function render() {
  const days = rangeDays();
  renderKpis(days); renderChart(days); renderWeekly(days); renderSeats(days); renderOt(days); renderDaily(days); renderNotes(days);
  renderTrends(); renderOtSpend(); renderBases(); renderPeople(); bindTips();
}

(function init() {
  const sel = $("f-base");
  sel.innerHTML = '<option value="All">All bases</option>' + DATA.bases.map((b) => '<option value="' + esc(b) + '">' + esc(b) + "</option>").join("");
  if (!DATA.days.length) { $("kpis").innerHTML = "<p>No weeks with schedule detail were found.</p>"; return; }
  const first = DATA.days[0].d, last = DATA.days[DATA.days.length - 1].d;
  state.from = first; state.to = last;
  ["f-from", "f-to"].forEach((id) => { $(id).min = first; $(id).max = last; });
  $("f-from").value = first; $("f-to").value = last;
  $("f-from").onchange = () => { state.from = $("f-from").value || first; render(); };
  $("f-to").onchange = () => { state.to = $("f-to").value || last; render(); };
  sel.onchange = () => { state.base = sel.value; render(); };
  $("only-notable").onchange = () => render();
  window.addEventListener("beforeprint", () => { $("daily-wrap").open = true; });
  $("f-shift").onchange = () => { state.shift = $("f-shift").value; render(); };
  render();
})();
"""


def _script(payload: dict) -> str:
    data = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return _SCRIPT.replace("__PAYLOAD__", data).replace(
        "__GENERATED__", datetime.now().strftime("%Y-%m-%d %H:%M")
    )


def build_parts(payload: dict) -> dict[str, str]:
    """Style, markup and script for placing the dashboard inside the app layout."""
    return {
        "style": _CSS,
        "body": '<div class="ld embedded">' + _BODY + '</div><div id="tip"></div>',
        "script": _script(payload),
    }


def build_html(payload: dict) -> str:
    """Return the standalone dashboard page for ``payload`` (no network use)."""
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        "<title>Clinical Staffing Dashboard</title>\n<style>\n"
        "body { margin: 0; background: #f4f6f8; }\n" + _CSS + "</style>\n</head>\n"
        '<body>\n<div class="ld">'
        + _BODY
        + '</div><div id="tip"></div>\n<script>'
        + _script(payload)
        + "</script>\n</body>\n</html>\n"
    )
