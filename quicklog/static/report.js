"use strict";

// Daily report: one day's sleep / feeds / nappies compared with published reference ranges for the baby's age.
// The comparison is a general reference only, not medical advice.
// Data comes from /api/report; language is shared with the home page (localStorage ql_lang).

const $ = (s) => document.querySelector(s);
let lang = localStorage.getItem("ql_lang") === "en" ? "en" : "zh";
let R = null;

const L = {
  zh: {
    title: (n) => `${n} 的日报`, home: "‹ 记录", switch_to: "EN",
    age: (d) => `出生第 ${d} 天（${Math.floor(d / 7)} 周 ${d % 7} 天）`,
    partial: (t) => `今天还没过完，截至 ${t}`, full: "全天",
    sleep: "睡眠", feeds: "喂奶", diapers: "尿布", pump: "泵奶",
    h: (s) => `${(s / 3600).toFixed(1)} 小时`, hm: (s) => `${Math.floor(s / 3600)} 小时 ${Math.round((s % 3600) / 60)} 分`,
    sleep_m: (d) => `${d.sleeps} 次 · 最长 ${(d.longest_sleep_s / 3600).toFixed(1)} 小时 · 夜里 ${(d.sleep_night_s / 3600).toFixed(1)} 小时`,
    feeds_v: (n) => `${n} 次`, feeds_m: (d) => [d.bottle_ml ? `瓶喂共 ${d.bottle_ml} ml` : "", d.avg_gap_s ? `平均隔 ${(d.avg_gap_s / 3600).toFixed(1)} 小时` : ""].filter(Boolean).join(" · "),
    diapers_v: (d) => `湿 ${d.wet} · 便 ${d.solid}`, diapers_m: (d) => `共换 ${d.changes} 次`,
    pump_v: (d) => `${d.pump_ml} ml`, pump_m: (d) => `${d.pumps} 次`,
    cry: "哭闹", cry_v: (d) => `${d.cries} 次`, bath: "洗澡", bath_v: (d) => `${d.baths} 次`,
    ms: (s) => (s < 60 ? `${s} 秒` : s < 3600 ? `${Math.round(s / 60)} 分钟` : L.zh.hm(s)),
    cry_m: (d) => `共 ${L.zh.ms(d.cry_s)} · 最长 ${L.zh.ms(d.longest_cry_s)} · 夜里 ${d.cry_night} 次`,
    h_assess: "今天怎么样", h_trend: "近 7 天睡眠", h_advice: "这个月龄的参考", h_res: "喂养资料和联系电话", open: "打开", region: "地区", region_other: "其他地区",
    region_none: "还没选地区：选一下，这里就会显示当地的喂养资料和联系电话。", tips_au: "下面的月龄说明来自澳洲公开资料，只是一般参考，不是医疗建议。",
    ref_only: "和公开范围对照的数字只是这个月龄的一般参考，不是医疗建议。",
    band: (a, b) => `参考 ${a}–${b} 小时`, nodata: "无数据",
    table: "看表格", cols: ["日期", "睡眠", "最长一觉", "喂奶", "瓶喂 ml", "湿", "便"],
    tip: (d) => `${d.date.slice(5)}：睡 ${(d.sleep_s / 3600).toFixed(1)} 小时（${d.sleeps} 次，最长 ${(d.longest_sleep_s / 3600).toFixed(1)}）· 喂 ${d.feeds} 次 · 湿 ${d.wet} 便 ${d.solid}`,
    upcoming: (u) => u.in_days > 0 ? `${u.in_days} 天后（${u.date}）` : u.in_days === 0 ? `今天（${u.date}）` : `${-u.in_days} 天前（${u.date}）`,
    src: "来源", level: { ok: "参考", note: "记录", warn: "参考", todo: "待补", ref: "参考" },
    disclaimer: "和公开范围对照的数字只是这个月龄的一般参考，不是医疗建议。",
  },
  en: {
    title: (n) => `${n}'s daily report`, home: "‹ Log", switch_to: "中文",
    age: (d) => `Day ${d} (${Math.floor(d / 7)} wk ${d % 7} d)`,
    partial: (t) => `Today so far, up to ${t}`, full: "Full day",
    sleep: "Sleep", feeds: "Feeds", diapers: "Nappies", pump: "Pumping",
    h: (s) => `${(s / 3600).toFixed(1)} h`, hm: (s) => `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`,
    sleep_m: (d) => `${d.sleeps} sleeps · longest ${(d.longest_sleep_s / 3600).toFixed(1)} h · night ${(d.sleep_night_s / 3600).toFixed(1)} h`,
    feeds_v: (n) => `${n}`, feeds_m: (d) => [d.bottle_ml ? `${d.bottle_ml} ml by bottle` : "", d.avg_gap_s ? `every ${(d.avg_gap_s / 3600).toFixed(1)} h` : ""].filter(Boolean).join(" · "),
    diapers_v: (d) => `${d.wet} wet · ${d.solid} solid`, diapers_m: (d) => `${d.changes} changes`,
    pump_v: (d) => `${d.pump_ml} ml`, pump_m: (d) => `${d.pumps} sessions`,
    cry: "Crying", cry_v: (d) => `${d.cries}×`, bath: "Bath", bath_v: (d) => `${d.baths}×`,
    ms: (s) => (s < 60 ? `${s} s` : s < 3600 ? `${Math.round(s / 60)} min` : L.en.hm(s)),
    cry_m: (d) => `${L.en.ms(d.cry_s)} total · longest ${L.en.ms(d.longest_cry_s)} · ${d.cry_night} at night`,
    h_assess: "How the day went", h_trend: "Sleep, last 7 days", h_advice: "References for this age", h_res: "Feeding guides and contacts", open: "Open", region: "Region", region_other: "Somewhere else",
    region_none: "No region chosen yet: pick one to see local feeding guides and contact numbers.", tips_au: "The age notes below use Australian public sources as a general reference only, not medical advice.",
    ref_only: "Figures compared with published ranges are a general reference for this age only, not medical advice.",
    band: (a, b) => `reference ${a}–${b} h`, nodata: "no data",
    table: "Show as table", cols: ["Date", "Sleep", "Longest", "Feeds", "Bottle ml", "Wet", "Solid"],
    tip: (d) => `${d.date.slice(5)}: slept ${(d.sleep_s / 3600).toFixed(1)} h (${d.sleeps}, longest ${(d.longest_sleep_s / 3600).toFixed(1)}) · ${d.feeds} feeds · ${d.wet} wet ${d.solid} solid`,
    upcoming: (u) => u.in_days > 0 ? `in ${u.in_days} days (${u.date})` : u.in_days === 0 ? `today (${u.date})` : `${-u.in_days} days ago (${u.date})`,
    src: "source", level: { ok: "Reference", note: "Log", warn: "Reference", todo: "To do", ref: "Reference" },
    disclaimer: "Figures compared with published ranges are a general reference for this age only, not medical advice.",
  },
};
const T = () => L[lang];
const ICON = { ok: "·", note: "ℹ", warn: "·", todo: "✎", ref: "·" };

async function load(day) {
  const headers = { "X-Lang": lang };
  const pin = localStorage.getItem("ql_pin");
  if (pin) headers["X-PIN"] = pin;
  const resp = await fetch(`/api/report${day ? `?day=${day}` : ""}`, { headers });
  if (resp.status === 401) {
    const p = prompt("请输入 PIN / Enter PIN");
    if (p !== null) { localStorage.setItem("ql_pin", p); return load(day); }
  }
  R = await resp.json();
  render();
}

function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function shift(n) {
  const d = new Date(R.date + "T12:00:00");
  d.setDate(d.getDate() + n);
  const iso = d.toISOString().slice(0, 10);
  if (iso > R.today) return;
  history.replaceState(null, "", `/report?day=${iso}`);
  load(iso);
}

function hasData(d) {
  return R.first_data && d.date >= R.first_data.slice(0, 10);
}

function render() {
  renderData();
  const t = T(), d = R.day;
  document.documentElement.lang = lang === "en" ? "en" : "zh-CN";
  $("#title").textContent = t.title(R.child.name);
  $("#age").textContent = t.age(R.advice.age_days);
  $("#home").textContent = t.home;
  $("#lang").textContent = t.switch_to;
  $("#date").textContent = R.date;
  $("#partial").textContent = R.complete ? t.full : t.partial(new Date().toTimeString().slice(0, 5));
  $("#next").disabled = R.date >= R.today;

  const tile = (k, v, m) => `<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="m">${esc(m)}</div></div>`;
  $("#tiles").innerHTML = tile(t.sleep, t.hm(d.sleep_s), t.sleep_m(d)) + tile(t.feeds, t.feeds_v(d.feeds), t.feeds_m(d)) +
    tile(t.diapers, t.diapers_v(d), t.diapers_m(d)) + tile(t.pump, t.pump_v(d), t.pump_m(d)) +
    (d.cries ? tile(t.cry, t.cry_v(d), t.cry_m(d)) : "") +
    (d.baths ? tile(t.bath, t.bath_v(d), "") : "");

  $("#h-assess").textContent = t.h_assess;
  $("#assess-note").textContent = t.ref_only;
  $("#assess").innerHTML = R.assessment.map((a) => {
    const links = a.srcs || (a.src ? [a.src] : []);
    const cites = links.map((u) => ` <a href="${esc(u)}" target="_blank" rel="noopener">${t.src} ↗</a>`).join("");
    return `<li class="lv-${a.level}"><span class="lv" aria-label="${esc(t.level[a.level])}">${ICON[a.level]} ${esc(t.level[a.level])}</span>${esc(a.text)}${cites}</li>`;
  }).join("");

  $("#h-trend").textContent = t.h_trend;
  $("#trend-src").innerHTML = R.ranges.sleep_src
    ? `<a href="${esc(R.ranges.sleep_src)}" target="_blank" rel="noopener">${t.src} ↗</a>` : "";
  renderChart();
  $("#table-sum").textContent = t.table;
  $("#table").innerHTML = `<tr>${t.cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>` + R.days.map((x) => hasData(x)
    ? `<tr${x.date === R.date ? ' class="sel"' : ""}><td>${x.date.slice(5)}</td><td>${(x.sleep_s / 3600).toFixed(1)}</td><td>${(x.longest_sleep_s / 3600).toFixed(1)}</td><td>${x.feeds}</td><td>${x.bottle_ml}</td><td>${x.wet}</td><td>${x.solid}</td></tr>`
    : `<tr><td>${x.date.slice(5)}</td><td colspan="6" class="sub">${esc(t.nodata)}</td></tr>`).join("");

  $("#h-advice").textContent = t.h_advice;
  $("#upcoming").innerHTML = R.advice.upcoming.map((u) =>
    `<li class="up"><strong>${esc(t.upcoming(u))}</strong> ${esc(u.text)} <a href="${esc(u.src)}" target="_blank" rel="noopener">${t.src} ↗</a></li>`).join("");
  $("#tips").innerHTML = R.advice.tips.map((x) =>
    `<li>${esc(x.text)} <a href="${esc(x.src)}" target="_blank" rel="noopener">${t.src} ↗</a></li>`).join("");
  $("#help").textContent = R.advice.help;
  const res = R.advice.resources || [];
  $("#tips-au").textContent = R.advice.tips_from_au && R.advice.tips.length ? t.tips_au : "";
  $("#res-block").hidden = false;
  $("#h-res").textContent = t.h_res;
  renderRegion();
  $("#resources").innerHTML = res.map((r) => `<li><strong>${esc(r.name)}</strong>${esc(r.text)}` +
    (r.phone ? ` <a class="tel" href="tel:${esc(r.phone.replace(/ /g, ""))}">📞 ${esc(r.phone)}</a>` : "") +
    ` <a href="${esc(r.url)}" target="_blank" rel="noopener">${t.open} ↗</a></li>`).join("") +
    (R.advice.region ? "" : `<li>${esc(t.region_none)}</li>`);
  $("#disclaimer").textContent = t.disclaimer;
}

// 7-day sleep bar chart: single series (no legend), reference range as a light band, selected day labelled
// directly, hover/tap for details
function renderChart() {
  const t = T();
  const W = 360, H = 190, padL = 26, padB = 24, padT = 18;   // drawn at phone width so text isn't scaled down
  const [lo, hi] = R.ranges.sleep_h;
  const maxH = Math.max(hi + 2, ...R.days.map((x) => x.sleep_s / 3600));
  const y = (h) => padT + (H - padT - padB) * (1 - h / maxH);
  const slot = (W - padL) / R.days.length, bw = Math.min(28, slot * 0.6);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(t.h_trend)}">`;
  svg += `<rect x="${padL}" y="${y(hi)}" width="${W - padL}" height="${y(lo) - y(hi)}" class="band"/>`;
  svg += `<text x="${W - 4}" y="${y(hi) - 4}" text-anchor="end" class="axis">${esc(t.band(lo, hi))}</text>`;
  for (let g = 0; g <= maxH; g += 6) {
    svg += `<line x1="${padL}" x2="${W}" y1="${y(g)}" y2="${y(g)}" class="grid"/><text x="${padL - 6}" y="${y(g) + 4}" text-anchor="end" class="axis">${g}</text>`;
  }
  R.days.forEach((x, i) => {
    const cx = padL + slot * i + slot / 2, h = x.sleep_s / 3600, sel = x.date === R.date;
    svg += `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="axis${sel ? " sel" : ""}">${x.date.slice(5)}</text>`;
    if (!hasData(x)) {
      svg += `<text x="${cx}" y="${y(1)}" text-anchor="middle" class="axis">—</text>`;
      return;
    }
    const top = y(h), base = y(0), r = Math.min(4, (base - top) / 2);
    svg += `<path d="M${cx - bw / 2},${base} V${top + r} q0,-${r} ${r},-${r} H${cx + bw / 2 - r} q${r},0 ${r},${r} V${base} Z" class="bar${sel ? " sel" : ""}"/>`;
    if (sel) svg += `<text x="${cx}" y="${top - 6}" text-anchor="middle" class="val">${h.toFixed(1)}</text>`;
    svg += `<rect x="${cx - slot / 2}" y="${padT}" width="${slot}" height="${H - padT - padB}" class="hit" data-i="${i}"/>`;
  });
  svg += "</svg>";
  $("#chart").innerHTML = svg;
  const tip = $("#tooltip");
  $("#chart").querySelectorAll(".hit").forEach((el) => {
    const show = () => {
      const x = R.days[Number(el.dataset.i)];
      tip.textContent = t.tip(x);
      tip.hidden = false;
    };
    el.addEventListener("mouseenter", show);
    el.addEventListener("click", show);
    el.addEventListener("mouseleave", () => (tip.hidden = true));
  });
}

$("#prev").addEventListener("click", () => shift(-1));
$("#next").addEventListener("click", () => shift(1));
$("#lang").addEventListener("click", () => {
  lang = lang === "en" ? "zh" : "en";
  localStorage.setItem("ql_lang", lang);
  load(R ? R.date : undefined);
});
load(new URLSearchParams(location.search).get("day") || undefined);

// ---- Data import / export (babylens.records v1, format in docs/records-format.md)
const DL = {
  zh: { h: "数据 · 导入导出", exp: "导出当天 JSON", imp: "导入 JSON…",
        preview: (c, s) => `将新增 ${c} 条，跳过 ${s} 条（已经有了）。确定导入？`,
        done: (c, s, e) => `已导入 ${c} 条，跳过 ${s} 条` + (e ? `，${e} 条失败（见控制台）` : ""),
        nothing: "文件里的记录都已经有了，没有需要导入的。", bad: "不是 BabyLens 导出的 JSON 文件",
        hint: "格式：babylens.records v1。每天 00:10 也会自动导出前一天到 data/exports/。" },
  en: { h: "Data · import / export", exp: "Export this day (JSON)", imp: "Import JSON…",
        preview: (c, s) => `${c} new records, ${s} already exist and will be skipped. Import?`,
        done: (c, s, e) => `Imported ${c}, skipped ${s}` + (e ? `, ${e} failed (see console)` : ""),
        nothing: "Everything in this file is already here; nothing to import.", bad: "Not a BabyLens JSON export",
        hint: "Format: babylens.records v1. The previous day is also exported to data/exports/ every night at 00:10." },
};

function dataHeaders(json) {
  const h = { "X-Lang": lang };
  if (json) h["Content-Type"] = "application/json";
  const pin = localStorage.getItem("ql_pin");
  if (pin) h["X-PIN"] = pin;
  return h;
}

function renderData() {
  const d = DL[lang];
  $("#h-data").textContent = d.h;
  $("#export").textContent = d.exp;
  $("#import-label").textContent = d.imp;
  if (!$("#data-msg").dataset.busy) $("#data-msg").textContent = d.hint;
}

$("#export").addEventListener("click", async () => {
  const day = R && R.date;
  const resp = await fetch(`/api/export?day=${day}`, { headers: dataHeaders() });
  if (!resp.ok) { $("#data-msg").textContent = (await resp.json()).detail || resp.statusText; return; }
  const url = URL.createObjectURL(await resp.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: `babylens-${day}.json` });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
});

$("#import").addEventListener("change", async (ev) => {
  const d = DL[lang], msg = $("#data-msg"), file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  let bundle;
  try { bundle = JSON.parse(await file.text()); } catch { msg.textContent = d.bad; return; }
  if (bundle.format !== "babylens.records") { msg.textContent = d.bad; return; }
  const post = (dry) => fetch(`/api/import${dry ? "?dry_run=true" : ""}`, { method: "POST", headers: dataHeaders(true), body: JSON.stringify(bundle) });
  const pre = await post(true);
  const p = await pre.json();
  if (!pre.ok) { msg.textContent = typeof p.detail === "string" ? p.detail : d.bad; console.warn(p); return; }
  if (!p.created) { msg.textContent = d.nothing; return; }
  if (!confirm(d.preview(p.created, p.skipped))) return;
  const res = await (await post(false)).json();
  if (res.errors && res.errors.length) console.warn("import errors", res.errors);
  msg.dataset.busy = "1";
  msg.textContent = d.done(res.created, res.skipped, (res.errors || []).length);
  load(R.date);
});

// Region picker in the resources section: saved on the server for every carer's phone
async function renderRegion() {
  const t = T();
  const box = $("#region-row");
  try {
    const resp = await fetch("/api/settings", { headers: dataHeaders() });
    if (!resp.ok) return;
    const st = await resp.json();
    const opts = st.regions.map((r) => `<option value="${esc(r.code)}"${r.code === st.region ? " selected" : ""}>${esc(r.name)}</option>`).join("") +
      `<option value="OTHER"${st.region === "OTHER" ? " selected" : ""}>${esc(t.region_other)}</option>`;
    box.innerHTML = `<label for="region-sel">${esc(t.region)}</label><select id="region-sel" class="region-select">` +
      (st.region ? "" : `<option value="" selected>—</option>`) + opts + `</select>`;
    $("#region-sel").addEventListener("change", async (e) => {
      if (!e.target.value) return;
      await fetch("/api/settings", { method: "POST", headers: dataHeaders(true), body: JSON.stringify({ region: e.target.value }) });
      load(R.date);
    });
  } catch { /* leave the picker out if settings can't be read */ }
}
