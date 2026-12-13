"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

let S = null;          // latest /api/state
let skew = 0;          // server time - local time (ms)
let milk = "breast milk";
let minutesAgo = 0;
let lastPoopId = null;
let busy = false;

// ------------------------------------------------------------ Language
// Toggled by the top-right button; the choice is stored on this device. The Chinese UI keeps small English
// captions; the English UI shows English only.
// Notes written to Baby Buddy (e.g. "quicklog" + Chinese left→right) don't follow the UI language;
// they're translated on display.

let lang = localStorage.getItem("ql_lang") === "en" ? "en" : "zh";

const I18N = {
  zh: {
    app: "宝宝记录", conn: "连接状态", bb_link: "完整记录 ›", report_link: "日报 ›", status: "当前状态",
    k_feed: "上次喂养 <span>Feeding</span>", k_diaper: "上次换尿布 <span>Diaper</span>",
    k_sleep: "睡眠 <span>Sleep</span>", k_today: "今天 <span>Today</span>",
    when_aria: "记录时间", when: "发生在 <span>When</span>", now: "现在",
    m5: "5 分钟前", m15: "15 分钟前", m30: "30 分钟前", h1: "1 小时前", h2: "2 小时前",
    custom: "自定义…", custom_aria: "自定义时间",
    h_feed: "喂养 <span>Feeding</span>",
    breast_left: "亲喂 · 左<small>Left breast</small>", breast_right: "亲喂 · 右<small>Right breast</small>",
    milk_breast: "母乳", milk_formula: "配方奶", milk_fortified: "强化母乳",
    bottle_hint: "瓶喂 Bottle · 点奶量直接记录（ml）；开喂时可先点「未记量」，喂完再点奶量", other: "其他",
    h_pump: "泵奶 <span>Pumping</span>",
    pump_hint: "点泵出的量直接记录（ml）；没量就点\"未记量\"，之后在下面列表里补", no_amount: "未记量",
    h_diaper: "换尿布 <span>Diaper</span>",
    wet_btn: "小便<small>Wet</small>", solid_btn: "大便<small>Solid</small>", both_btn: "都有<small>Both</small>",
    color_q: "大便颜色？<span>Colour (optional)</span>",
    c_yellow: "黄", c_green: "绿", c_brown: "棕", c_orange: "橙", c_black: "黑", c_red: "红", c_white: "白", c_gray: "灰",
    color_hint: "胎便期过后出现这种颜色，请及时咨询医生。<br>Ask a doctor if this appears after the meconium stage.",
    h_sleep: "睡眠 <span>Sleep</span>", sleep_start: "开始睡觉<small>Start sleep</small>",
    sleep_hint: "婴儿床里的睡眠由摄像头自动记录；在怀里、推车里睡时用这个。",
    h_recent: "最近 24 小时 <span>Recent</span>", undo: "撤销 Undo",
    switch_to: "EN", locale: "zh-CN",

    side: { left: "左", right: "右" },
    method: {
      "left breast": "亲喂 · 左", "right breast": "亲喂 · 右", "both breasts": "亲喂 · 双侧",
      bottle: "瓶喂", "parent fed": "家长喂", "self fed": "自主进食",
    },
    milk: { "breast milk": "母乳", formula: "配方奶", "fortified breast milk": "强化母乳", "solid food": "辅食" },
    error: (s) => `出错了（${s}）`,
    just_now: "刚刚",
    since: (h, m) => (h ? (m ? `${h} 小时 ${m} 分` : `${h} 小时`) : `${m} 分钟`),
    ago: (x) => `${x}前`,
    hm: (h, m) => (h ? `${h} 小时 ${m} 分` : `${m} 分钟`),
    age_days: (d) => `${d} 天`, age_weeks: (w, d) => `${w} 周 ${d} 天`, age_months: (m) => `${m} 个月`,
    child_title: (n) => `${n} 的记录`,
    where: { crib: "在婴儿床", table: "在尿布台", arms: "喂奶 / 拍嗝" }, where_away: "不在床上",
    none: "还没有",
    asleep: "睡眠中", since_clock: (t) => `从 ${t} 开始`,
    awake_for: (x) => `醒了 ${x}`, last_slept: (x) => `上次睡了 ${x}`,
    today_feeds: (n) => `喂 ${n} 次`, today_wet: (n) => `小便 ${n}`, today_solid: (n) => `大便 ${n}`,
    today_sleep: (x) => `睡 ${x}`, today_pump: (n, ml) => `泵 ${n} 次${ml ? ` ${ml} ml` : ""}`,
    badge: "该这侧",
    wet: "小便", solid: "大便", color_in: (c) => `（${c}）`,
    feeding_now: (sides) => `亲喂中 · ${sides}`, switch_side: (s) => `换${s}侧`, done: "喂完了", cancel: "取消",
    sleeping: "睡眠中 Sleeping", woke: "醒了 Woke up",
    empty: "还没有记录。点上面的按钮开始。",
    pumping: "泵奶", pump_missing: "量未记 · 点这里补",
    cry: "哭闹",
    cry_sub: (dur, why, actual) => `${dur} · ` + (actual ? `原因：${actual}（已确认）` : `${why ? `可能：${why} · ` : ""}点这里确认原因`),
    cry_pick_title: "这次哭闹实际是因为？", cry_pick_hint: (why) => (why ? `系统猜的是「${why}」。` : "") + "选实际原因，用来训练哭声识别；不是宝宝在哭就选最后一个。",
    cry_clear: "清除确认", cry_labeled: (x, n) => `已确认：${x}${n ? `（存了 ${n} 段声音用于训练）` : ""}`, cry_unlabeled: "已清除确认",
    today_cry: (n, dur) => `哭 ${n} 次 ${dur}`, secs: (n) => `${n} 秒`,
    reasons: { hungry: "饿了", burping: "需要拍嗝", belly_pain: "肚子不舒服", discomfort: "需要安抚", tired: "困了", diaper: "要换尿布",
               other: "其他原因", not_crying: "不是宝宝在哭" },
    nap: "小睡", sleep: "睡眠", auto: " · 自动", del: "删除",
    ask_pump: "泵出多少 ml？", pump_updated: (ml) => `已更新泵奶量 ${ml} ml`,
    confirm_del: (x) => `删除这条记录？\n${x}`, deleted: "已删除",
    confirm_cancel: "取消这个计时？不会生成记录。", timer_cancelled: "已取消计时",
    switched: (s) => `换到${s}侧`,
    feed_logged: (x) => `已记录亲喂 ${x}`, sleep_logged: (x) => `已记录睡眠 ${x}`,
    when_at: (x) => `（${x}）`, when_h: (h) => `（${h} 小时前）`, when_m: (m) => `（${m} 分钟前）`,
    future: "不能选将来的时间", too_old: (n) => `最多只能补记 ${n} 天内的`,
    feed_started: (s) => `开始亲喂 · ${s}侧`,
    ask_ml: "奶量（ml）", bottle_logged: (x) => `已记录瓶喂 ${x}`,
    bottle_pending: (x) => `已记录瓶喂 ${x}（未记量）· 喂完点奶量会补进这一条`,
    bottle_filled: (x, t) => `已补进 ${t} 开始的瓶喂：${x}`, feed_pending: "奶量待补（点这里）",
    pump_logged: (x) => `已记录泵奶 ${x}`, pump_no_amount: "（未记量）",
    diaper_logged: (x) => `已记录${x}`,
    diaper_merged: (x, t) => `摄像头 ${t} 已记下这次换尿布，已改为：${x}`,
    feed_merged: (x, t) => `已补进摄像头 ${t} 记的这次喂奶：${x}`, feed_missing: "摄像头记录 · 奶量待补（点这里）",
    feed_cam: "摄像头记录", ask_feed_ml: "这次喝了多少 ml？", feed_amount_set: (ml) => `已补奶量 ${ml} ml`,
    cam_unconfirmed: "摄像头记录 · 大小便待确认", cam_confirmed: "摄像头记录",
    color_set: (c) => `颜色：${c}`, sleep_started: (w) => `开始记录睡眠${w}`, undone: "已撤销",
    region_title: "你们在哪个国家或地区？", region_hint: "日报里的喂养资料和求助电话按这里显示，以后可以在日报页面改。列表里没有的话请选“其他地区”，不要选邻近的国家：各地的急救和热线号码不一样。",
    region_other: "其他地区", save: "保存", region_set: (x) => `地区：${x}`,
    h_bath: "洗澡 <span>Bath</span>", bath_btn: "洗澡<small>Bath</small>", bath: "洗澡",
    bath_logged: (w) => `已记录洗澡${w}`, today_bath: (n) => `洗澡 ${n} 次`,
  },
  en: {
    app: "Baby Log", conn: "Connection", bb_link: "Full records ›", report_link: "Report ›", status: "Current status",
    k_feed: "Last feed", k_diaper: "Last diaper", k_sleep: "Sleep", k_today: "Today",
    when_aria: "When it happened", when: "When", now: "Now",
    m5: "5 min ago", m15: "15 min ago", m30: "30 min ago", h1: "1 hr ago", h2: "2 hr ago",
    custom: "Custom…", custom_aria: "Custom time",
    h_feed: "Feeding",
    breast_left: "Breast · Left", breast_right: "Breast · Right",
    milk_breast: "Breast milk", milk_formula: "Formula", milk_fortified: "Fortified",
    bottle_hint: "Bottle · tap an amount to log it (ml); or tap \"No amount\" when you start and the amount when done", other: "Other",
    h_pump: "Pumping",
    pump_hint: "Tap the amount pumped to log it (ml). Didn't measure? Tap \"No amount\" and fill it in from the list below later.",
    no_amount: "No amount",
    h_diaper: "Diaper",
    wet_btn: "Wet", solid_btn: "Solid", both_btn: "Both",
    color_q: "Poo colour? (optional)",
    c_yellow: "Yellow", c_green: "Green", c_brown: "Brown", c_orange: "Orange",
    c_black: "Black", c_red: "Red", c_white: "White", c_gray: "Grey",
    color_hint: "Ask a doctor if this colour appears after the meconium stage.",
    h_sleep: "Sleep", sleep_start: "Start sleep",
    sleep_hint: "Sleep in the crib is logged automatically by the camera. Use this for sleep in arms or in the pram.",
    h_recent: "Last 24 hours", undo: "Undo",
    switch_to: "中文", locale: "en-GB",

    side: { left: "Left", right: "Right" },
    method: {
      "left breast": "Breast · Left", "right breast": "Breast · Right", "both breasts": "Breast · Both",
      bottle: "Bottle", "parent fed": "Parent fed", "self fed": "Self fed",
    },
    milk: { "breast milk": "Breast milk", formula: "Formula", "fortified breast milk": "Fortified breast milk", "solid food": "Solid food" },
    error: (s) => `Something went wrong (${s})`,
    just_now: "just now",
    since: (h, m) => (h ? (m ? `${h} h ${m} min` : `${h} h`) : `${m} min`),
    ago: (x) => `${x} ago`,
    hm: (h, m) => (h ? `${h} h ${m} min` : `${m} min`),
    age_days: (d) => `${d} ${d === 1 ? "day" : "days"} old`,
    age_weeks: (w, d) => `${w} wk ${d} d old`,
    age_months: (m) => `${m} months old`,
    child_title: (n) => `${n}'s log`,
    where: { crib: "In the crib", table: "On the changing table", arms: "Feeding / burping" }, where_away: "Out of the crib",
    none: "None yet",
    asleep: "Asleep", since_clock: (t) => `Since ${t}`,
    awake_for: (x) => `Awake ${x}`, last_slept: (x) => `Last slept ${x}`,
    today_feeds: (n) => `${n} ${n === 1 ? "feed" : "feeds"}`, today_wet: (n) => `Wet ${n}`, today_solid: (n) => `Solid ${n}`,
    today_sleep: (x) => `Slept ${x}`, today_pump: (n, ml) => `Pumped ${n}×${ml ? ` ${ml} ml` : ""}`,
    badge: "Next",
    wet: "Wet", solid: "Solid", color_in: (c) => ` (${c.toLowerCase()})`,
    feeding_now: (sides) => `Breastfeeding · ${sides}`, switch_side: (s) => `Switch to ${s}`, done: "Done", cancel: "Cancel",
    sleeping: "Sleeping", woke: "Woke up",
    empty: "No records yet. Tap a button above to start.",
    pumping: "Pumping", pump_missing: "No amount · tap to add",
    cry: "Crying",
    cry_sub: (dur, why, actual) => `${dur} · ` + (actual ? `Reason: ${actual} (confirmed)` : `${why ? `maybe ${why} · ` : ""}tap to confirm the reason`),
    cry_pick_title: "What was this crying really about?", cry_pick_hint: (why) => (why ? `The system guessed "${why}". ` : "") + "Pick the real reason to train the cry model; choose the last one if it wasn't the baby crying.",
    cry_clear: "Clear", cry_labeled: (x, n) => `Confirmed: ${x}${n ? ` (${n} audio clips saved for training)` : ""}`, cry_unlabeled: "Confirmation cleared",
    today_cry: (n, dur) => `Cried ${n}× ${dur}`, secs: (n) => `${n} s`,
    reasons: { hungry: "hungry", burping: "needs burping", belly_pain: "tummy pain", discomfort: "needs settling", tired: "tired", diaper: "needs a nappy change",
               other: "something else", not_crying: "not the baby crying" },
    nap: "Nap", sleep: "Sleep", auto: " · auto", del: "Delete",
    ask_pump: "How many ml pumped?", pump_updated: (ml) => `Pumping updated: ${ml} ml`,
    confirm_del: (x) => `Delete this entry?\n${x}`, deleted: "Deleted",
    confirm_cancel: "Cancel this timer? Nothing will be logged.", timer_cancelled: "Timer cancelled",
    switched: (s) => `Switched to ${s}`,
    feed_logged: (x) => `Breastfeed logged: ${x}`, sleep_logged: (x) => `Sleep logged: ${x}`,
    when_at: (x) => ` (${x})`, when_h: (h) => ` (${h} hr ago)`, when_m: (m) => ` (${m} min ago)`,
    future: "Can't pick a time in the future", too_old: (n) => `You can only log up to ${n} days back`,
    feed_started: (s) => `Breastfeed started · ${s}`,
    ask_ml: "Amount (ml)", bottle_logged: (x) => `Bottle logged: ${x}`,
    bottle_pending: (x) => `Bottle logged: ${x} (no amount) · tap an amount when done to fill it in`,
    bottle_filled: (x, t) => `Added to the bottle started at ${t}: ${x}`, feed_pending: "Amount missing (tap to add)",
    pump_logged: (x) => `Pumping logged: ${x}`, pump_no_amount: "(no amount)",
    diaper_logged: (x) => `Logged ${x}`,
    diaper_merged: (x, t) => `Camera logged this change at ${t}; updated to: ${x}`,
    feed_merged: (x, t) => `Added to the feed the camera logged at ${t}: ${x}`, feed_missing: "Camera · amount missing (tap to add)",
    feed_cam: "Camera", ask_feed_ml: "How many ml did he drink?", feed_amount_set: (ml) => `Amount added: ${ml} ml`,
    cam_unconfirmed: "Camera · wet/solid not confirmed", cam_confirmed: "Camera",
    color_set: (c) => `Colour: ${c}`, sleep_started: (w) => `Sleep started${w}`, undone: "Undone",
    region_title: "Which country or region are you in?", region_hint: "The report shows feeding guides and helplines for it. You can change it on the report page. Not listed? Pick “Somewhere else” rather than a neighbouring country: emergency and helpline numbers differ.",
    region_other: "Somewhere else", save: "Save", region_set: (x) => `Region: ${x}`,
    h_bath: "Bath", bath_btn: "Bath", bath: "Bath",
    bath_logged: (w) => `Bath logged${w}`, today_bath: (n) => `${n} ${n === 1 ? "bath" : "baths"}`,
  },
};

const T = () => I18N[lang];
const COLOR_KEYS = ["yellow", "green", "brown", "orange", "black", "red", "white", "gray"];
const colorName = (c) => (COLOR_KEYS.includes(c) ? T()[`c_${c}`] : c);
const WARN_COLORS = new Set(["red", "white", "gray", "black"]);

function applyLang() {
  const t = T();
  document.documentElement.lang = lang === "en" ? "en" : "zh-CN";
  document.title = lang === "en" ? "Baby Log" : "宝宝记录 Quick Log";
  $$("[data-i18n]").forEach((el) => { el.innerHTML = t[el.dataset.i18n]; });
  $$("[data-i18n-title]").forEach((el) => { el.title = t[el.dataset.i18nTitle]; });
  $$("[data-i18n-aria]").forEach((el) => el.setAttribute("aria-label", t[el.dataset.i18nAria]));
  $("#lang").textContent = t.switch_to;
  $("#when-custom-text").textContent = customAt ? fmtAt(customAt) : t.custom;
  if (S) render();
}

function setLang(l) {
  lang = l;
  localStorage.setItem("ql_lang", l);
  applyLang();
}

// ------------------------------------------------------------ Network

async function api(method, path, body) {
  const headers = { "Content-Type": "application/json", "X-Lang": lang };
  const pin = localStorage.getItem("ql_pin");
  if (pin) headers["X-PIN"] = pin;
  const resp = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (resp.status === 401) {
    const p = prompt("请输入 PIN / Enter PIN");
    if (p !== null) { localStorage.setItem("ql_pin", p); return api(method, path, body); }
  }
  const data = resp.status === 204 ? null : await resp.json().catch(() => null);
  if (!resp.ok) throw new Error((data && typeof data.detail === "string" && data.detail) || T().error(resp.status));
  return data;
}

async function refresh() {
  try {
    S = await api("GET", "/api/state");
    skew = new Date(S.now).getTime() - Date.now();
    $("#conn").className = "dot ok";
    render();
  } catch (e) {
    $("#conn").className = "dot bad";
    toast(e.message, null, true);
  }
}

// Write actions: guard against double taps; on success show a toast (with undo) and refresh
async function act(fn, msg, undo) {
  if (busy) return;
  busy = true;
  setButtons(true);
  try {
    const res = await fn();
    if (navigator.vibrate) navigator.vibrate(30);
    toast(typeof msg === "function" ? msg(res) : msg, undo ? () => undo(res) : null);
    resetWhen();
    await refresh();
    return res;
  } catch (e) {
    toast(e.message, null, true);
  } finally {
    busy = false;
    setButtons(false);
  }
}

function setButtons(disabled) {
  $$("main button").forEach((b) => (b.disabled = disabled));
}

// ------------------------------------------------------------ Time formatting

const serverNow = () => Date.now() + skew;

function minutesSince(iso) {
  return Math.max(0, Math.floor((serverNow() - new Date(iso)) / 60000));
}

// Duration without "ago": 5 min / 2 h 5 min
function since(iso) {
  const min = minutesSince(iso);
  if (min < 1) return T().just_now;
  return T().since(Math.floor(min / 60), min % 60);
}

function ago(iso) {
  return minutesSince(iso) < 1 ? T().just_now : T().ago(since(iso));
}

function clock(iso) {
  const d = new Date(iso);
  return d.toLocaleTimeString(T().locale, { hour: "2-digit", minute: "2-digit", hour12: false });
}

function dur(sec) {
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
}

function cryDur(sec) {
  return sec < 60 ? T().secs(sec) : hm(sec);
}

function hm(sec) {
  return T().hm(Math.floor(sec / 3600), Math.round((sec % 3600) / 60));
}

function age(birth) {
  const days = Math.floor((serverNow() - new Date(birth + "T00:00:00")) / 86400000);
  if (days < 14) return T().age_days(days);
  if (days < 120) return T().age_weeks(Math.floor(days / 7), days % 7);
  return T().age_months(Math.floor(days / 30.44));
}

const sideName = (s) => T().side[s] || s;
const methodName = (m) => T().method[m] || m;
const milkName = (m) => T().milk[m] || m;

// ------------------------------------------------------------ Rendering

function render() {
  const t = T();
  $("#child-name").textContent = t.child_title(S.child.name);
  // Location as judged by the camera: cot / changing table / neither = feeding & burping
  const w = S.where;
  const whereText = !w || !w.where ? "" : (w.since ? `${t.where[w.where]} · ${since(w.since)}` : t.where_away);
  $("#child-age").textContent = [age(S.child.birth_date), whereText].filter(Boolean).join(" · ");

  const f = S.last.feeding;
  setCard("#st-feed", f ? ago(f.start) : t.none, f ? `${methodName(f.method)}${f.amount ? ` · ${f.amount} ml` : ""} · ${clock(f.start)}` : "");
  const c = S.last.change;
  setCard("#st-diaper", c ? ago(c.time) : t.none, c ? `${diaperText(c)} · ${clock(c.time)}` : "");

  const sleepTimer = S.timers.find((x) => x.kind === "sleep");
  const sl = S.last.sleep;
  if (sleepTimer) setCard("#st-sleep", t.asleep, t.since_clock(clock(sleepTimer.start)));
  else if (sl) setCard("#st-sleep", t.awake_for(since(sl.end)), t.last_slept(hm((new Date(sl.end) - new Date(sl.start)) / 1000)));
  else setCard("#st-sleep", t.none, "");

  const d = S.today;
  setCard("#st-today", t.today_feeds(d.feedings), [t.today_wet(d.wet), t.today_solid(d.solid), t.today_sleep(hm(d.sleep_seconds)),
    d.pumps ? t.today_pump(d.pumps, d.pump_ml) : "", d.cries ? t.today_cry(d.cries, cryDur(d.cry_seconds)) : "",
    d.baths ? t.today_bath(d.baths) : ""].filter(Boolean).join(" · "));

  // Suggested side for the next feed
  $$("#breast-buttons .badge").forEach((b) => b.remove());
  if (S.next_side) {
    const btn = $(`#breast-buttons [data-side="${S.next_side}"]`);
    if (btn) btn.insertAdjacentHTML("beforeend", `<span class="badge">${t.badge}</span>`);
  }

  const feedTimer = S.timers.find((x) => x.kind === "feed");
  $$("#breast-buttons button").forEach((b) => (b.hidden = !!feedTimer));
  $("#sleep-start").hidden = !!sleepTimer;

  renderTimers();
  renderRecent();
}

function setCard(sel, v, m) {
  $(sel + " .v").textContent = v;
  $(sel + " .m").textContent = m;
}

function diaperText(c) {
  const parts = [];
  if (c.wet) parts.push(T().wet);
  if (c.solid) parts.push(T().solid + (c.color ? T().color_in(colorName(c.color)) : ""));
  return parts.join(" + ");
}

// Side sequence in breastfeed notes ("quicklog" + Chinese left→right→left), shown in the current language
function sidesFromNotes(notes) {
  const zh = { "左": "left", "右": "right" };
  return notes.slice(9).split("→").map((s) => sideName(zh[s] || s)).join(" → ");
}

function renderTimers() {
  const t = T();
  const box = $("#timers");
  box.innerHTML = "";
  for (const tm of S.timers) {
    const el = document.createElement("div");
    el.className = `timer ${tm.kind}`;
    if (tm.kind === "feed") {
      const cur = tm.sides[tm.sides.length - 1] || "left";
      const other = cur === "left" ? "right" : "left";
      el.innerHTML = `
        <div class="head"><span class="title">${t.feeding_now(tm.sides.map(sideName).join(" → "))}</span><span class="clock" data-start="${tm.start}"></span></div>
        <div class="acts">
          <button data-act="switch" data-side="${other}">${t.switch_side(sideName(other))}</button>
          <button data-act="finish" class="primary">${t.done}</button>
          <button data-act="cancel">${t.cancel}</button>
        </div>`;
    } else {
      el.innerHTML = `
        <div class="head"><span class="title">${t.sleeping}</span><span class="clock" data-start="${tm.start}"></span></div>
        <div class="acts two">
          <button data-act="finish" class="primary">${t.woke}</button>
          <button data-act="cancel">${t.cancel}</button>
        </div>`;
    }
    el.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => timerAction(tm, b)));
    box.appendChild(el);
  }
  tick();
}

function renderRecent() {
  const t = T();
  const ul = $("#recent");
  ul.innerHTML = "";
  if (!S.recent.length) {
    ul.innerHTML = `<li class="empty">${t.empty}</li>`;
    return;
  }
  for (const r of S.recent) {
    let ico, what, sub = "";
    if (r.kind === "feedings") {
      ico = "🍼";
      what = methodName(r.method);
      const d = (new Date(r.time) - new Date(r.start)) / 1000;
      const order = (r.notes || "").startsWith("quicklog ") && r.method === "both breasts" ? sidesFromNotes(r.notes) : "";
      const cam = (r.notes || "").includes("babywatch 自动记录（喂奶");
      const camText = cam ? (r.amount ? t.feed_cam : t.feed_missing)
                          : (r.method === "bottle" && !r.amount ? t.feed_pending : "");
      sub = [milkName(r.type), r.amount ? `${r.amount} ml` : "", d >= 60 ? hm(d) : "", order, camText].filter(Boolean).join(" · ");
    } else if (r.kind === "changes") {
      ico = r.solid ? "💩" : "💧";
      what = diaperText(r);
      const notes = r.notes || "";
      if (notes.includes("尿布台摄像头")) sub = notes.includes("quicklog") ? t.cam_confirmed : t.cam_unconfirmed;
    } else if (r.kind === "notes" && r.cry) {
      ico = "😭";
      what = t.cry;
      sub = t.cry_sub(cryDur(r.duration), r.reason ? t.reasons[r.reason] || r.reason : "",
                      r.actual ? t.reasons[r.actual] || r.actual : "");
    } else if (r.kind === "notes" && r.bath) {
      ico = "🛁";
      what = t.bath;
    } else if (r.kind === "pumping") {
      ico = "🥛";
      what = t.pumping;
      sub = r.amount ? `${r.amount} ml` : t.pump_missing;
    } else {
      ico = "😴";
      what = r.nap ? t.nap : t.sleep;
      sub = `${clock(r.start)}–${clock(r.time)} · ${hm((new Date(r.time) - new Date(r.start)) / 1000)}` + ((r.notes || "").includes("babywatch") ? t.auto : "");
    }
    const li = document.createElement("li");
    li.innerHTML = `<span class="ico">${ico}</span><span class="what">${what}<small>${sub}</small></span><span class="t">${clock(r.kind === "feedings" ? r.start : r.time)}</span><button class="del" title="${t.del}">✕</button>`;
    if (r.kind === "feedings" && r.method === "bottle") {   // tapping a bottle feed lets you add / edit the amount
      li.querySelector(".what").addEventListener("click", () => {
        const ml = prompt(T().ask_feed_ml, r.amount || "");
        if (!ml || isNaN(Number(ml)) || Number(ml) <= 0) return;
        act(() => api("PATCH", `/api/feed/${r.id}/amount`, { amount: Number(ml) }), T().feed_amount_set(Number(ml)));
      });
    }
    if (r.kind === "notes" && r.cry) {
      li.querySelector(".what").addEventListener("click", () => pickCryReason(r));
    }
    if (r.kind === "pumping") {
      li.querySelector(".what").addEventListener("click", () => {
        const ml = prompt(T().ask_pump, r.amount || "");
        if (ml === null || ml === "" || isNaN(Number(ml)) || Number(ml) < 0) return;
        act(() => api("PATCH", `/api/pump/${r.id}/amount`, { amount: Number(ml) }), T().pump_updated(Number(ml)));
      });
    }
    li.querySelector(".del").addEventListener("click", () => {
      if (!confirm(T().confirm_del(`${what} ${clock(r.time)}`))) return;
      act(() => api("DELETE", `/api/entry/${r.kind}/${r.id}`), T().deleted);
    });
    ul.appendChild(li);
  }
}

function tick() {
  $$(".clock[data-start]").forEach((el) => (el.textContent = dur((serverNow() - new Date(el.dataset.start)) / 1000)));
}

// ------------------------------------------------------------ Actions

function timerAction(tm, btn) {
  const t = T();
  const a = btn.dataset.act;
  if (a === "cancel") {
    if (!confirm(t.confirm_cancel)) return;
    return act(() => api("DELETE", `/api/timer/${tm.id}`), t.timer_cancelled);
  }
  if (tm.kind === "feed" && a === "switch") {
    return act(() => api("POST", "/api/feed/switch", { timer_id: tm.id, side: btn.dataset.side }), t.switched(sideName(btn.dataset.side)));
  }
  if (tm.kind === "feed" && a === "finish") {
    return act(() => api("POST", "/api/feed/finish", { timer_id: tm.id }),
      (r) => T().feed_logged(hm((new Date(r.end) - new Date(r.start)) / 1000)),
      (r) => api("DELETE", `/api/entry/feedings/${r.id}`));
  }
  if (tm.kind === "sleep" && a === "finish") {
    return act(() => api("POST", "/api/sleep/finish", { timer_id: tm.id }),
      (r) => T().sleep_logged(hm((new Date(r.end) - new Date(r.start)) / 1000)),
      (r) => api("DELETE", `/api/entry/sleep/${r.id}`));
  }
}

// Custom time is stored as an absolute instant and converted to "minutes ago" on submit,
// so it stays accurate even if you wait a while after picking it
let customAt = null;
const MAX_DAYS = 7;

function mins() {
  return customAt ? Math.max(0, Math.round((Date.now() - customAt) / 60000)) : minutesAgo;
}

function fmtAt(d) {
  const p = (n) => String(n).padStart(2, "0");
  const today = new Date().toDateString() === d.toDateString();
  // Chinese: month/day; English: day/month (Australian style)
  const date = lang === "en" ? `${d.getDate()}/${d.getMonth() + 1} ` : `${d.getMonth() + 1}/${d.getDate()} `;
  return `${today ? "" : date}${p(d.getHours())}:${p(d.getMinutes())}`;
}

function localInputValue(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}

function whenText() {
  if (customAt) return T().when_at(fmtAt(customAt));
  if (!minutesAgo) return "";
  return minutesAgo >= 60 ? T().when_h(minutesAgo / 60) : T().when_m(minutesAgo);
}

function selectWhen(el) {
  $$("#when button, #when-custom").forEach((x) => x.classList.toggle("on", x === el));
}

function resetWhen() {
  minutesAgo = 0;
  customAt = null;
  $("#when-input").value = "";
  $("#when-custom-text").textContent = T().custom;
  selectWhen($('#when button[data-min="0"]'));
}

function bind() {
  $("#lang").addEventListener("click", () => setLang(lang === "en" ? "zh" : "en"));

  $$("#when button").forEach((b) => b.addEventListener("click", () => {
    minutesAgo = Number(b.dataset.min);
    customAt = null;
    $("#when-custom-text").textContent = T().custom;
    selectWhen(b);
  }));

  const input = $("#when-input");
  const prime = () => {             // before each open, update range and default to now
    const now = new Date();
    input.max = localInputValue(now);
    input.min = localInputValue(new Date(now - MAX_DAYS * 864e5));
    if (!input.value) input.value = localInputValue(customAt || now);
  };
  input.addEventListener("focus", prime);
  input.addEventListener("click", prime);
  input.addEventListener("change", () => {
    if (!input.value) return resetWhen();
    const d = new Date(input.value);   // datetime-local is parsed in the phone's local time zone
    if (d > Date.now() + 60000) { toast(T().future, null, true); return resetWhen(); }
    if (Date.now() - d > MAX_DAYS * 864e5) { toast(T().too_old(MAX_DAYS), null, true); return resetWhen(); }
    customAt = d;
    minutesAgo = 0;
    $("#when-custom-text").textContent = fmtAt(d);
    selectWhen($("#when-custom"));
  });

  $$("#breast-buttons button").forEach((b) => b.addEventListener("click", () => {
    act(() => api("POST", "/api/feed/start", { side: b.dataset.side }), T().feed_started(sideName(b.dataset.side)),
      (r) => api("DELETE", `/api/timer/${r.id}`));
  }));

  $$("#milk button").forEach((b) => b.addEventListener("click", () => {
    milk = b.dataset.milk;
    $$("#milk button").forEach((x) => x.classList.toggle("on", x === b));
  }));

  $$("#amounts button").forEach((b) => b.addEventListener("click", () => {
    let ml = b.dataset.ml;
    if (ml === "other") {
      ml = prompt(T().ask_ml);
      if (!ml || isNaN(Number(ml)) || Number(ml) <= 0) return;
    }
    const amount = Number(ml);   // 0 = no amount yet; tap an amount after the feed to fill it in
    const label = amount ? `${milkName(milk)} ${amount} ml${whenText()}` : `${milkName(milk)}${whenText()}`;
    act(() => api("POST", "/api/feed/bottle", { milk, amount, minutes_ago: mins() }),
      (r) => (!r.merged ? (amount ? T().bottle_logged(label) : T().bottle_pending(label))
              : (r.notes || "").includes("babywatch 自动记录（喂奶") ? T().feed_merged(label, clock(r.start))
              : T().bottle_filled(label, clock(r.start))),
      (r) => (r.merged ? api("POST", `/api/feed/${r.id}/restore`, r.previous)
                       : api("DELETE", `/api/entry/feedings/${r.id}`)));
  }));

  $$("#pump-amounts button").forEach((b) => b.addEventListener("click", () => {
    let ml = b.dataset.ml;
    if (ml === "other") {
      ml = prompt(T().ask_pump);
      if (!ml || isNaN(Number(ml)) || Number(ml) <= 0) return;
    }
    const amount = Number(ml);
    act(() => api("POST", "/api/pump", { amount, minutes_ago: mins() }),
      T().pump_logged(`${amount ? amount + " ml" : T().pump_no_amount}${whenText()}`),
      (r) => api("DELETE", `/api/entry/pumping/${r.id}`));
  }));

  $$(".diaper").forEach((b) => b.addEventListener("click", async () => {
    const wet = !!b.dataset.wet, solid = !!b.dataset.solid;
    const t = T();
    const label = `${wet && solid ? `${t.wet} + ${t.solid}` : wet ? t.wet : t.solid}`;
    const when = whenText();
    // If the camera already logged this nappy change, the server updates that entry (merged); undo restores it
    const res = await act(() => api("POST", "/api/diaper", { wet, solid, minutes_ago: mins() }),
      (r) => (r.merged ? T().diaper_merged(label, clock(r.time)) : T().diaper_logged(label + when)),
      (r) => {
        hideColors();
        return r.merged ? api("POST", `/api/diaper/${r.id}/restore`, r.previous)
                        : api("DELETE", `/api/entry/changes/${r.id}`);
      });
    if (res && solid) showColors(res.id); else hideColors();
  }));

  $$("#colors button").forEach((b) => b.addEventListener("click", () => {
    if (!lastPoopId) return;
    const color = b.dataset.color;
    $$("#colors button").forEach((x) => x.classList.toggle("on", x === b));
    $("#color-hint").hidden = !WARN_COLORS.has(color);
    act(() => api("PATCH", `/api/diaper/${lastPoopId}/color`, { color }), T().color_set(colorName(color)));
  }));

  $("#bath").addEventListener("click", () => {
    act(() => api("POST", "/api/bath", { minutes_ago: mins() }), T().bath_logged(whenText()),
      (r) => api("DELETE", `/api/entry/notes/${r.id}`));
  });

  $("#sleep-start").addEventListener("click", () => {
    act(() => api("POST", "/api/sleep/start", { minutes_ago: mins() }), T().sleep_started(whenText()),
      (r) => api("DELETE", `/api/timer/${r.id}`));
  });

  $("#toast-undo").addEventListener("click", async () => {
    const fn = toastUndo;
    hideToast();
    if (!fn) return;
    try { await fn(); toast(T().undone); } catch (e) { toast(e.message, null, true); }
    refresh();
  });

  const link = $("#bb-link");
  link.href = `${location.protocol}//${location.hostname}:8000/`;

  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  setInterval(tick, 1000);
  setInterval(() => { if (!document.hidden && !busy) refresh(); }, 30000);
  setInterval(() => { if (S) render(); }, 60000);   // refresh "x min ago"
}

let colorTimer = null;
function showColors(id) {
  lastPoopId = id;
  $$("#colors button").forEach((x) => x.classList.remove("on"));
  $("#color-hint").hidden = true;
  $("#color-panel").hidden = false;
  clearTimeout(colorTimer);
  colorTimer = setTimeout(hideColors, 60000);
}
function hideColors() {
  lastPoopId = null;
  $("#color-panel").hidden = true;
}

// ------------------------------------------------------------ Toast

let toastUndo = null, toastTimer = null;
function toast(msg, undo = null, err = false) {
  toastUndo = undo;
  $("#toast-msg").textContent = msg;
  $("#toast-undo").hidden = !undo;
  $("#toast").classList.toggle("err", err);
  $("#toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, undo ? 8000 : 4000);
}
function hideToast() {
  $("#toast").hidden = true;
  toastUndo = null;
}

bind();
applyLang();
refresh().then(askRegion);

// Region: picked once and kept on the server (all carers' phones share it); it decides the report's feeding
// guides and helplines
async function askRegion() {
  let st;
  try { st = await api("GET", "/api/settings"); } catch { return; }
  if (st.region) return;
  const t = T();
  const dlg = document.createElement("dialog");
  dlg.className = "sheet";
  dlg.innerHTML = `<h2>${t.region_title}</h2><p class="sub">${t.region_hint}</p>
    <select id="region-pick" class="region-select">${st.regions.map((r) => `<option value="${r.code}">${r.name}</option>`).join("")}
      <option value="OTHER">${t.region_other}</option></select>
    <div class="sheet-acts"><button type="button" class="primary" data-save>${t.save}</button></div>`;
  document.body.appendChild(dlg);
  dlg.querySelector("[data-save]").addEventListener("click", () => {
    const sel = dlg.querySelector("#region-pick");
    const name = sel.options[sel.selectedIndex].text;
    dlg.close();
    act(() => api("POST", "/api/settings", { region: sel.value }), T().region_set(name));
  });
  dlg.showModal();
}

// Crying episode: parent confirms the actual cause (written back to Baby Buddy; the audio clip is saved
// as training data)
const CRY_LABELS = ["hungry", "burping", "belly_pain", "discomfort", "tired", "diaper", "other", "not_crying"];

function pickCryReason(r) {
  const t = T();
  let dlg = document.getElementById("cry-dlg");
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "cry-dlg";
    dlg.className = "sheet";
    document.body.appendChild(dlg);
  }
  const guess = r.reason ? t.reasons[r.reason] || r.reason : "";
  dlg.innerHTML = `<h2>${t.cry_pick_title}</h2><p class="sub">${t.cry_pick_hint(guess)}</p>
    <div class="chips">${CRY_LABELS.map((l) => `<button type="button" data-l="${l}" class="${r.actual === l ? "on" : ""}">${t.reasons[l]}</button>`).join("")}</div>
    <div class="sheet-acts">${r.actual ? `<button type="button" data-l="">${t.cry_clear}</button>` : ""}<button type="button" data-close>${t.cancel}</button></div>`;
  dlg.querySelectorAll("[data-l]").forEach((b) => b.addEventListener("click", () => {
    dlg.close();
    const label = b.dataset.l || null;
    const before = r.actual || null;
    act(() => api("POST", `/api/cry/${r.id}/reason`, { label }),
      (res) => (label ? T().cry_labeled(T().reasons[label], res.saved_clips) : T().cry_unlabeled),
      () => api("POST", `/api/cry/${r.id}/reason`, { label: before }).then(refresh));
  }));
  dlg.querySelector("[data-close]").addEventListener("click", () => dlg.close());
  dlg.showModal();
}
