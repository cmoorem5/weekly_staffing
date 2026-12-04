"""Self-contained HTML for the leadership staffing dashboard.

One file, no network: the data is embedded as JSON, the charts are inline SVG,
and nothing loads from outside the page, so it opens offline and survives being
emailed. ``build_html`` takes the dict from
``leadership_dashboard.load_dashboard_data``.
"""

from __future__ import annotations

import json
from datetime import datetime

_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Clinical Staffing Dashboard</title>
<style>
:root {
  --navy: #0f2742; --bg: #f4f6f8; --card: #ffffff; --ink: #1c2530; --muted: #5b6673;
  --line: #dde2e8; --series-1: #257de0; --series-2: #f47230;
  --ok: #1d7a3c; --watch: #946200; --act: #b3261e;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--bg); color: var(--ink); line-height: 1.45; }
.wrap { max-width: 1280px; margin: 0 auto; padding: 16px; }
header { background: var(--navy); color: #fff; border-radius: 8px; padding: 18px 22px; margin-bottom: 14px; }
header h1 { font-size: 20px; font-weight: 650; }
header p { font-size: 13px; opacity: .85; margin-top: 2px; }
.filters { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 14px; align-items: end; }
.filters label { display: block; font-size: 11px; text-transform: uppercase; letter-spacing: .5px; opacity: .8; margin-bottom: 3px; }
.filters select, .filters input { padding: 6px 8px; border-radius: 5px; border: 1px solid #5c7391; background: #fff; color: var(--ink); font-size: 13px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin-bottom: 14px; }
.kpi { background: var(--card); border-radius: 8px; padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); border-top: 4px solid var(--line); }
.kpi.ok { border-top-color: var(--ok); } .kpi.watch { border-top-color: var(--watch); } .kpi.act { border-top-color: var(--act); }
.kpi h2 { font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .4px; color: var(--muted); }
.kpi .big { font-size: 26px; font-weight: 700; margin: 4px 0 2px; }
.kpi .sub { font-size: 12.5px; color: var(--muted); }
.kpi .tag { display: inline-block; font-size: 11.5px; font-weight: 700; margin-top: 6px; }
.kpi .tag.ok { color: var(--ok); } .kpi .tag.watch { color: var(--watch); } .kpi .tag.act { color: var(--act); }
.kpi .scope { font-size: 11px; color: var(--muted); font-style: italic; }
section.card { background: var(--card); border-radius: 8px; padding: 16px 18px; box-shadow: 0 1px 3px rgba(0,0,0,.08); margin-bottom: 14px; }
section.card h2 { font-size: 15px; margin-bottom: 8px; }
.legend { display: flex; gap: 18px; font-size: 12.5px; margin-bottom: 6px; color: var(--ink); }
.legend i { display: inline-block; width: 12px; height: 12px; border-radius: 2px; margin-right: 6px; vertical-align: -1px; }
.legend i.dash { height: 0; border-top: 2px dashed var(--muted); width: 18px; border-radius: 0; }
svg text { font-family: inherit; fill: var(--ink); }
.two { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; margin-bottom: 14px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th { text-align: left; font-size: 11.5px; text-transform: uppercase; letter-spacing: .4px; color: var(--muted); border-bottom: 2px solid var(--line); padding: 7px 8px; white-space: nowrap; }
td { padding: 7px 8px; border-bottom: 1px solid #eef1f4; vertical-align: top; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
tr.total td { font-weight: 700; border-top: 2px solid var(--line); }
.scroll { max-height: 440px; overflow: auto; }
details > summary { cursor: pointer; list-style: revert; }
details > summary h2 { display: inline; margin: 0; }
details label { display: block; margin: 10px 0 8px; }
.halo { paint-order: stroke; stroke: #fff; stroke-width: 4px; stroke-linejoin: round; }
.note { font-size: 12.5px; color: var(--muted); margin-top: 6px; }
ul.notes { margin-left: 18px; font-size: 13px; }
ul.notes li { margin-bottom: 6px; }
#tip { position: fixed; pointer-events: none; background: #1c2530; color: #fff; padding: 6px 9px; border-radius: 5px; font-size: 12px; display: none; z-index: 9; max-width: 260px; }
.bar { cursor: default; }
.bar:hover rect { opacity: .85; }
footer { font-size: 12px; color: var(--muted); padding: 6px 2px 20px; }
@media print { body { background: #fff; } .filters { display: none; } section.card, .kpi { box-shadow: none; border: 1px solid var(--line); break-inside: avoid; } .scroll { max-height: none; overflow: visible; } }
</style>
</head>
<body>
<div class="wrap">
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

<section class="card">
  <h2>Weekly vehicle shifts in service, as a share of plan</h2>
  <div class="legend">
    <span><i style="background:var(--series-1)"></i>Planned vehicles in service</span>
    <span><i style="background:var(--series-2)"></i>Extra vehicles above the daily plan</span>
    <span><i class="dash"></i>Plan (100%)</span>
  </div>
  <div id="chart"></div>
  <p class="note" id="chart-note"></p>
</section>

<section class="card">
  <h2>Weekly detail</h2>
  <div class="scroll"><table id="weekly"></table></div>
</section>

<div class="two">
  <section class="card"><h2>Which seat was open</h2><div id="seats"></div></section>
  <section class="card"><h2>Overtime shifts used</h2><div id="ot"></div></section>
</div>

<section class="card">
  <details id="daily-wrap">
    <summary><h2>Daily detail</h2> <span class="note" id="daily-count"></span></summary>
    <label class="note"><input type="checkbox" id="only-notable" checked> Only days with an open vehicle, an extra vehicle, or a vehicle out of service</label>
    <div class="scroll"><table id="daily"></table></div>
  </details>
</section>

<section class="card">
  <h2>Data notes and limits</h2>
  <ul class="notes" id="notes"></ul>
</section>
<footer id="foot"></footer>
</div>
<div id="tip"></div>

<script>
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
      '<rect x="' + cx + '" y="' + y(covered) + '" width="' + bw + '" height="' + (y(0) - y(covered)) + '" rx="3" fill="#257de0"/>' +
      (extra > 0 ? '<rect x="' + cx + '" y="' + y(covered + extra) + '" width="' + bw + '" height="' + (y(covered) - y(covered + extra) - 2) + '" rx="3" fill="#f47230"/>' : "") +
      '<rect x="' + cx + '" y="' + T + '" width="' + bw + '" height="' + (H - T - B) + '" fill="transparent"/></g>' +
      '<text x="' + (cx + bw / 2) + '" y="' + ly + '" class="halo" font-size="11" font-weight="600" text-anchor="middle">' + ((r.ins / r.plan) * 100).toFixed(1) + "%</text>" +
      '<text x="' + (cx + bw / 2) + '" y="' + (H - 12) + '" font-size="11" text-anchor="middle" fill="#5b6673">' + r.w.slice(5).replace("-", "/") + "</text>";
  });
  svg += "</svg>";
  $("chart").innerHTML = svg;
  document.querySelectorAll(".bar").forEach((g) => {
    g.addEventListener("mousemove", (e) => {
      const t = $("tip"); const p = g.getAttribute("data-tip").split("|");
      t.innerHTML = "<b>" + p[0] + "</b><br>" + p[1] + "<br>" + p[2];
      t.style.display = "block"; t.style.left = e.clientX + 14 + "px"; t.style.top = e.clientY + 14 + "px";
    });
    g.addEventListener("mouseleave", () => { $("tip").style.display = "none"; });
  });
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
</script>
</body>
</html>
"""


def build_html(payload: dict) -> str:
    """Return the dashboard page for ``payload`` (data embedded, no network use)."""
    data = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return _TEMPLATE.replace("__PAYLOAD__", data).replace(
        "__GENERATED__", datetime.now().strftime("%Y-%m-%d %H:%M")
    )
