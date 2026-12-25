// Shows what the v2 files hold. No science is recomputed here and all file text goes in as text.
import { createMap } from "./map.js";

const el = (id) => document.getElementById(id);
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MODEL_NAMES = { era5: "ERA5", gfs: "GFS", icon: "ICON", ecmwf: "ECMWF" };
const STALE_HOURS = 6;
// Latest is rebuilt every 3 hours on its own branch, so the site is not redeployed for it.
const LATEST_URL = "https://raw.githubusercontent.com/parthmehrotra-py/smoketrace-live/latest-data/latest.json";
// The box fires are fetched in (LIVE_BBOX in backend/app/config.py) and the hours each path is traced.
const FIRE_AREA = { west: 73.5, south: 27, east: 79, north: 33 };
const PATH_HOURS = 48;
const OUTSIDE_SHARE_SHOWN = 0.1;
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

const format = (options) => {
  const f = new Intl.DateTimeFormat("en-GB", options);
  return (value) => f.format(value);
};
const longDay = format({ timeZone: "UTC", day: "numeric", month: "long", year: "numeric" });
const shortDay = format({ timeZone: "UTC", day: "numeric", month: "long" });
const monthName = format({ timeZone: "UTC", month: "long", year: "numeric" });
const istDay = format({ timeZone: "Asia/Kolkata", day: "numeric", month: "long", year: "numeric" });
const istClock = format({ timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const istStamp = format({
  timeZone: "Asia/Kolkata", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const istWeekday = format({ timeZone: "Asia/Kolkata", weekday: "short" });
const dayDate = (day) => new Date(`${day}T00:00:00Z`);
const count = (n) => n.toLocaleString("en-GB");
const plural = (n, word) => `${count(n)} ${word}${n === 1 ? "" : "s"}`;
const join = (items) => items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
const names = (models) => join(models.map((m) => MODEL_NAMES[m]));
const percent = (share) => share > 0 && share * 100 < 1 ? "<1%" : `${Math.round(share * 100)}%`;
const areaName = (area) => area.country === "PAK" ? `${area.district} (Pakistan)` : area.district;
const node = (tag, text, className) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
};

// Theme: the system's until the visitor chooses. CSS follows the data-theme attribute.
const systemDark = matchMedia("(prefers-color-scheme: dark)");
let choice = null;
try { choice = localStorage.getItem("theme"); } catch { /* Storage blocked: follow the system. */ }
if (choice !== "light" && choice !== "dark") choice = null;
const isDark = () => (choice ?? (systemDark.matches ? "dark" : "light")) === "dark";

function showTheme() {
  if (choice) document.documentElement.dataset.theme = choice;
  el("theme").textContent = isDark() ? "Light theme" : "Dark theme";
}

showTheme();
const map = createMap(el("map"), el("air"), el("wind"), el("labels"), el("map-note"), isDark());

el("theme").addEventListener("click", () => {
  choice = isDark() ? "light" : "dark";
  try { localStorage.setItem("theme", choice); } catch { /* The choice lasts for this visit. */ }
  showTheme();
  map.theme(isDark());
});
systemDark.addEventListener("change", () => {
  if (choice) return;
  showTheme();
  map.theme(isDark());
});
let sequence = 0, indexRequest, index, snapshot = null, hours = 24, timer = 0, shownDay = "";

// Shape checks for the fields this page reads.
const isNumber = Number.isFinite;
const isText = (v) => typeof v === "string" && v !== "";
const isCount = (v) => Number.isInteger(v) && v >= 0;
const isTime = (v) => isText(v) && isNumber(Date.parse(v));
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const all = (list, test) => Array.isArray(list) && list.every(test);
const isModels = (list) => all(list, (m) => Object.hasOwn(MODEL_NAMES, m));
const isGroup = (g) => isObject(g) && isNumber(g.share) && isNumber(g.top_fire_share) && isCount(g.detection_count)
  && isCount(g.supported_count) && isModels(g.models_agreeing) && typeof g.sensitive === "boolean";

function validIndex(data) {
  return data?.schema_version === 2 && (data.default_date === null || DAY.test(data.default_date))
    && all(data.days, (d) => isObject(d) && DAY.test(d.date) && isNumber(dayDate(d.date).getTime())
      && (d.status === "failed" ? isText(d.error)
        : isText(d.sha256) && isCount(d.supported) && d.file === `${d.date}.json`));
}

// Files built before the heat source screen have none of its three fields.
function validHeat(d) {
  const { heat_sources: list, heat_source_check: check } = d;
  if (list === undefined && check === undefined && d.summary?.heat_sources === undefined) return true;
  return all(list, (s) => isObject(s) && isNumber(s.lat) && isNumber(s.lon) && isNumber(s.frp_mw) && isTime(s.acquired_at))
    && d.summary?.heat_sources === list.length
    && (check === null || (isObject(check) && isNumber(check.radius_km) && isCount(check.min_dates)
      && isNumber(check.min_span_days)));
}

function validSnapshot(d) {
  if (d?.schema_version !== 2 || !isText(d.model_version) || d.dataset_kind !== "observations" || !validHeat(d)
      || !isTime(d.target_at) || !isTime(d.generated_at) || !["agree", "disagree", "none_near"].includes(d.status)) {
    return false;
  }
  const field = d.wind_field;
  const cells = field?.lats?.length * field?.lons?.length;
  const frames = (list) => all(list, (f) => all(f, isNumber) && f.length === cells) && list.length === field.times.length;
  return isCount(d.summary?.detections) && isCount(d.summary.supported)
    && isModels(d.wind_models) && isObject(d.wind_failures)
    && Object.keys(d.wind_failures).every((m) => Object.hasOwn(MODEL_NAMES, m))
    && isModels(d.mixing_height_filled) && isText(d.fire_product) && isNumber(d.settings?.area_model_share)
    && all(d.areas, (a) => isGroup(a) && isText(a.district) && isText(a.country))
    && (d.unlocated === null || isGroup(d.unlocated))
    && all(d.fires, (f) => isObject(f) && isNumber(f.lat) && isNumber(f.lon) && isNumber(f.frp_mw) && f.frp_mw >= 0
      && isTime(f.acquired_at) && isModels(f.models_passing) && typeof f.supported === "boolean"
      && (f.models_passing.length ? isNumber(f.closest_km) && isNumber(f.closest_lag_h) : true))
    && all(d.paths, (p) => isObject(p) && typeof p.central === "boolean"
      && all(p.points, (q) => Array.isArray(q) && q.length === 2 && q.every(isNumber)))
    && all(field?.times, isTime) && field.times.length > 1
    && all(field.lats, isNumber) && all(field.lons, isNumber) && field.lats.length > 1 && field.lons.length > 1
    && frames(field.u) && frames(field.v);
}

async function read(path) {
  const response = await fetch(path, { cache: "no-cache" });
  if (!response.ok) throw Object.assign(new Error("unavailable"), { missing: response.status === 404 });
  return response.arrayBuffer();
}

const parse = (bytes) => JSON.parse(new TextDecoder().decode(bytes));

function loadIndex() {
  indexRequest ??= read("./data/v2/index.json").then((bytes) => {
    const data = parse(bytes);
    if (!validIndex(data)) throw new Error("invalid index");
    data.days.sort((a, b) => a.date.localeCompare(b.date));
    index = data;
    return data;
  }).catch((error) => {
    indexRequest = undefined;
    throw error;
  });
  return indexRequest;
}

async function loadDay(entry) {
  const bytes = await read(`./data/v2/${entry.date}.json`);
  if (crypto.subtle) {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    if (Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("") !== entry.sha256) {
      throw new Error("checksum");
    }
  }
  const data = parse(bytes);
  if (!validSnapshot(data) || data.mode !== "archive" || data.target_at.slice(0, 10) !== entry.date) {
    throw new Error("invalid day");
  }
  return data;
}

// Time control
function setTime(value) {
  hours = value;
  el("slider").value = -value;
  if (snapshot) {
    const at = new Date(Date.parse(snapshot.target_at) - value * 36e5);
    el("clock").textContent = `${istWeekday(at)} ${istStamp(at)} IST`;
    el("ago").textContent = value ? `${value} h before arrival` : "Arrival in Delhi";
    el("slider").setAttribute("aria-valuetext", `${el("clock").textContent}, ${el("ago").textContent}`);
  }
  map.setTime(value);
}

function stop() {
  clearInterval(timer);
  timer = 0;
  el("play").textContent = "Play";
}

el("slider").addEventListener("input", (event) => { stop(); setTime(-event.target.value); });
el("play").addEventListener("click", () => {
  if (timer) return stop();
  if (hours >= 48) setTime(0);
  el("play").textContent = "Pause";
  timer = setInterval(() => hours >= 48 ? stop() : setTime(hours + 1), reduced.matches ? 600 : 192);
});

// Finding and areas
const key = (row) => JSON.stringify([row.country, row.district]);

// Says why the map can light far more fires than the finding names.
function spreadNote(data, agreed) {
  const districts = new Set(data.areas.filter((a) => a.supported_count > 0).map(key)).size;
  if (districts <= agreed.length) return "";
  const start = `Supported fires lie in ${plural(districts, "district")}.`;
  if (!agreed.length) return `${start} None is an area at least two models agree on.`;
  const share = percent(agreed.reduce((sum, a) => sum + a.share, 0));
  return agreed.length === 1
    ? `${start} The 1 listed below is the area at least two models agree on, and holds ${share} of the modelled influence.`
    : `${start} The ${agreed.length} listed below are the areas at least two models agree on, and hold ${share} of the modelled influence.`;
}

// Path points are hourly [lat, lon], counted back from arrival. A missing hour means the path was cut off.
function outsideNote(data) {
  let missed = 0;
  for (const { points } of data.paths) {
    for (let hour = 1; hour <= PATH_HOURS; hour++) {
      const [lat, lon] = points[hour] ?? [];
      if (!(lat >= FIRE_AREA.south && lat <= FIRE_AREA.north && lon >= FIRE_AREA.west && lon <= FIRE_AREA.east)) missed++;
    }
  }
  const share = missed / (data.paths.length * PATH_HOURS);
  if (!(share >= OUTSIDE_SHARE_SHOWN)) return "";
  const { west, south, east, north } = FIRE_AREA;
  return `Fires were searched only between ${west}-${east}\u00b0E and ${south}-${north}\u00b0N. `
    + `${percent(share)} of the modelled path time fell outside that area, so fires there would be missed.`;
}

function finding(data) {
  const at = new Date(data.target_at);
  const agreed = data.areas.filter((a) => a.models_agreeing.length >= 2);
  const named = agreed.slice(0, 3);
  const title = data.status === "agree" && named.length
    ? `Air reaching Delhi passed near fires in ${join(named.map(areaName))}`
    : data.status === "none_near" ? "No detected fires near the paths inside the area searched"
      : "The weather models disagree on which fires Delhi's air passed";
  const missing = Object.keys(data.wind_failures);
  const { supported, detections } = data.summary;
  const lede = `${count(supported)} of ${plural(detections, "fire detection")} in the 48 hours before `
    + `${istClock(at)} IST on ${istDay(at)} ${supported === 1 ? "was" : "were"} supported by at least two weather models. `
    + `Models used: ${names(data.wind_models)}.${missing.length ? ` Missing: ${names(missing)}.` : ""}`;
  const fragile = data.status === "agree" ? named.filter((a) => a.sensitive).map(areaName) : [];
  return {
    title, lede, outside: outsideNote(data), spread: spreadNote(data, agreed),
    fragile: fragile.length
      ? `${join(fragile)} ${fragile.length === 1 ? "depends" : "each depend"} on a single detection for ${fragile.length === 1 ? "its" : "their"} place in the list.`
      : "",
  };
}

function detail(area, members) {
  const panel = node("div", undefined, "panel");
  const supported = members.filter((m) => m.fire.supported);
  panel.append(node("p", `${plural(area.detection_count, "detection")} here in the 48 hours, `
    + `${count(area.supported_count)} supported by at least two weather models.`));
  if (area.top_fire_share >= 0.5 && area.detection_count > 1) {
    panel.append(node("p", `One detection holds ${percent(area.top_fire_share)} of this area's influence.`));
  }
  const list = node("ul");
  list.tabIndex = 0;
  list.setAttribute("aria-label", `Supported detections in ${areaName(area)}`);
  for (const { fire } of supported) {
    list.append(node("li", `${istStamp(new Date(fire.acquired_at))} IST, ${fire.frp_mw} MW, `
      + `closest approach ${fire.closest_km} km, ${names(fire.models_passing)}`));
  }
  panel.append(list);
  return panel;
}

let open = null;

function select(button, area) {
  stop();
  const same = open === button;
  open?.setAttribute("aria-expanded", "false");
  open?.removeAttribute("aria-controls");
  open?.parentElement.querySelector(".panel")?.remove();
  open = null;
  map.select(new Set());
  if (same) return;
  const members = snapshot.fires.map((fire, id) => ({ fire, id }))
    .filter(({ fire }) => fire.district === area.district && fire.country === area.country);
  const panel = detail(area, members);
  panel.id = "area-panel";
  button.after(panel);
  button.setAttribute("aria-expanded", "true");
  button.setAttribute("aria-controls", panel.id);
  open = button;
  map.select(new Set(members.map((m) => m.id)));
  const strongest = members.filter((m) => m.fire.supported)
    .reduce((best, m) => !best || m.fire.frp_mw > best.fire.frp_mw ? m : best, null);
  if (strongest) setTime(Math.min(48, Math.max(0, Math.round(strongest.fire.closest_lag_h))));
}

function row(area, models, showSupported) {
  const item = node("li");
  const button = node("button");
  button.type = "button";
  button.setAttribute("aria-expanded", "false");
  button.append(node("b", areaName(area)), node("span", `${area.models_agreeing.length} of ${models} models`));
  if (showSupported) button.append(node("span", `${count(area.supported_count)} supported`));
  button.append(node("span", percent(area.share), "share"));
  if (area.sensitive) button.append(node("small", "Depends on one detection"));
  button.addEventListener("click", () => select(button, area));
  item.append(button);
  return item;
}

function results(data) {
  open = null;
  const models = data.wind_models.length;
  const passed = new Set(data.fires.filter((f) => f.models_passing.length).map(key));
  const agreed = data.areas.filter((a) => a.models_agreeing.length >= 2);
  const others = data.areas.filter((a) => a.models_agreeing.length < 2 && passed.has(key(a)));
  const rest = data.areas.filter((a) => !agreed.includes(a) && !others.includes(a));
  el("agreed").hidden = data.status !== "agree";
  const least = `${Math.round(data.settings.area_model_share * 100)}%`;
  el("list-rule").textContent = `Areas with at least two agreeing models. An area needs at least ${least} of a model's `
    + "influence to count for that model, so a district with supported fires can be missing here. "
    + "The percentage is the area's share of modelled influence.";
  el("count-rule").textContent = `A model counts for an area when its paths pass a fire there and the area holds at `
    + `least ${least} of that model's influence.`;
  el("areas").replaceChildren(...agreed.map((a) => row(a, models)));
  el("more-areas").replaceChildren(...others.map((a) => row(a, models, true)));
  el("others").hidden = !others.length;
  el("others").open = false;
  const unpassed = rest.reduce((sum, a) => sum + a.detection_count, 0);
  el("unpassed").textContent = rest.length
    ? `No path passed the ${plural(unpassed, "detection")} in ${plural(rest.length, "other district")}.` : "";

  // With no fire near a path there is no order to explain, and the list that holds the count above is hidden.
  const none = data.status === "none_near";
  el("order-rule").hidden = none;
  el("none-passed").hidden = !(none && data.summary.detections);
  el("none-passed").textContent = `Detections no path passed: ${count(data.summary.detections)}.`;

  const facts = [
    `Fire product: ${data.fire_product}.`,
    `File built ${istStamp(new Date(data.generated_at))} IST.`,
    ...data.mixing_height_filled.map((m) =>
      `${MODEL_NAMES[m]} has no mixing height. It was filled from the other models at the same place and hour.`),
  ];
  if (data.unlocated) {
    const outside = data.fires.filter((f) => f.district === null);
    facts.push(`${plural(data.unlocated.detection_count, "detection")} fell outside the mapped districts, `
      + `${count(data.unlocated.supported_count)} of them supported.`,
    ...outside.filter((f) => f.supported).map((f) => `Outside districts: ${istStamp(new Date(f.acquired_at))} IST, `
      + `${f.frp_mw} MW, closest approach ${f.closest_km} km, ${names(f.models_passing)}.`));
  }
  const failure = index?.days.find((d) => d.date === shownDay)?.last_failure;
  if (failure) facts.push("A later rebuild of this day failed. This is the last successful build.");
  el("facts").replaceChildren(...facts.map((text) => node("li", text)));
}

function heat(data) {
  const sources = data?.heat_sources ?? [];
  const one = sources.length === 1;
  el("heat").hidden = el("key-heat").hidden = !sources.length;
  el("heat-line").textContent = `${plural(sources.length, "detection")} left out as `
    + `${one ? "a repeated heat source" : "repeated heat sources"}, such as kilns or factories.`;
  el("heat-list").replaceChildren(...sources.map((s) => node("li", `${s.district
    ? areaName(s) : "Outside mapped districts"}, ${istStamp(new Date(s.acquired_at))} IST, ${s.frp_mw} MW`)));
}

function render(data) {
  snapshot = data;
  const text = finding(data);
  el("title").textContent = text.title;
  el("lede").textContent = text.lede;
  el("outside").textContent = text.outside;
  el("outside").hidden = !text.outside;
  el("spread").textContent = text.spread;
  el("spread").hidden = !text.spread;
  el("fragile").textContent = text.fragile;
  el("fragile").hidden = !text.fragile;
  el("way-out").hidden = true;
  results(data);
  heat(data);
  el("results").hidden = false;
  el("play").disabled = el("slider").disabled = false;
  map.show(data);
  setTime(24);
}

function clear(title, lede = "", link) {
  stop();
  snapshot = null;
  open = null;
  el("title").textContent = title;
  el("lede").textContent = lede;
  el("outside").hidden = el("spread").hidden = el("fragile").hidden = true;
  el("way-out").hidden = !link;
  if (link) {
    el("way-link").href = link.href;
    el("way-link").textContent = link.text;
  }
  el("results").hidden = true;
  heat(null);
  el("play").disabled = el("slider").disabled = true;
  el("clock").textContent = el("ago").textContent = "";
  el("slider").removeAttribute("aria-valuetext");
  map.show(null);
}

// Date choice
const built = () => index.days.filter((d) => d.status !== "failed");
const go = (day) => { location.hash = `day/${day}`; };

function neighbour(step) {
  const days = built();
  return step < 0 ? days.findLast((d) => d.date < shownDay) : days.find((d) => d.date > shownDay);
}

function calendar() {
  const year = (DAY.test(shownDay) ? shownDay : index.default_date ?? index.days.at(-1)?.date ?? "").slice(0, 4);
  const listed = index.days.filter((d) => d.date.startsWith(year));
  if (!listed.length) return [];
  const found = new Map(listed.map((d) => [d.date, d]));
  const days = [];
  for (let t = dayDate(listed[0].date); t <= dayDate(listed.at(-1).date); t = new Date(t.getTime() + 864e5)) {
    const date = t.toISOString().slice(0, 10);
    days.push(found.get(date) ?? { date, status: "absent" });
  }
  return days;
}

function strip() {
  const days = calendar();
  const svg = el("strip");
  const top = Math.max(1, ...days.map((d) => d.supported ?? 0));
  svg.setAttribute("viewBox", `0 0 ${days.length || 1} 44`);
  svg.replaceChildren(...days.map((day, i) => {
    const bar = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    const missing = day.status === "failed" || day.status === "absent";
    const height = missing ? 3 : (day.supported / top) * 44;
    bar.setAttribute("x", i + 0.15);
    bar.setAttribute("width", missing ? 0.35 : 0.7);
    bar.setAttribute("y", 44 - height);
    bar.setAttribute("height", height);
    bar.setAttribute("class", `${missing ? "gap" : "bar"}${day.date === shownDay ? " on" : ""}`);
    return bar;
  }));
  svg.onclick = (event) => {
    const box = svg.getBoundingClientRect();
    const day = days[Math.floor(((event.clientX - box.left) / box.width) * days.length)];
    if (day?.supported !== undefined) go(day.date);
  };
  el("strip-caption").textContent = days.length
    ? `Supported detections per day, ${shortDay(dayDate(days[0].date))} to ${longDay(dayDate(days.at(-1).date))}. Short marks are missing dates.`
    : "";
}

// "1 and 2 October 2026": days of one month share its name.
function dateList(dates) {
  const months = new Map();
  for (const date of dates) {
    const month = monthName(dayDate(date));
    if (!months.has(month)) months.set(month, []);
    months.get(month).push(Number(date.slice(8)));
  }
  return join([...months].map(([month, days]) => `${join(days.map(String))} ${month}`));
}

function missingNote() {
  const reasons = new Map();
  for (const day of index.days.filter((d) => d.status === "failed")) {
    if (!reasons.has(day.error)) reasons.set(day.error, []);
    reasons.get(day.error).push(day.date);
  }
  const text = [...reasons].map(([code, dates]) => {
    const one = dates.length === 1;
    const why = code === "window_not_available"
      ? `no single FIRMS product covers the 48 hours before ${one ? "it" : "them"}` : `the build failed (${code})`;
    return `${dateList(dates)} ${one ? "is" : "are"} not available: ${why}.`;
  });
  const absent = calendar().filter((d) => d.status === "absent").length;
  if (absent) text.push(`${plural(absent, "other date")} in this range ${absent === 1 ? "has" : "have"} not been built.`);
  el("missing").textContent = text.join(" ");
  el("missing").hidden = !text.length;
}

function dateControl() {
  const select = el("date");
  const groups = new Map();
  for (const day of built()) {
    const month = monthName(dayDate(day.date));
    if (!groups.has(month)) {
      const group = node("optgroup");
      group.label = month;
      groups.set(month, group);
    }
    const option = node("option", `${shortDay(dayDate(day.date))}, ${plural(day.supported, "supported fire")}`);
    option.value = day.date;
    groups.get(month).append(option);
  }
  select.replaceChildren(...groups.values());
  if (!built().some((d) => d.date === shownDay)) {
    const placeholder = node("option", "Choose a date");
    placeholder.value = "";
    placeholder.disabled = true;
    select.prepend(placeholder);
    select.value = "";
  } else {
    select.value = shownDay;
  }
  el("prev").disabled = !neighbour(-1);
  el("next").disabled = !neighbour(1);
  strip();
  missingNote();
  el("dates").hidden = false;
}

el("date").addEventListener("change", (event) => go(event.target.value));
el("prev").addEventListener("click", () => { const d = neighbour(-1); if (d) go(d.date); });
el("next").addEventListener("click", () => { const d = neighbour(1); if (d) go(d.date); });

// Views
async function showDay(requested, mine) {
  clear("Loading");
  let data;
  try {
    data = await loadIndex();
  } catch {
    if (mine === sequence) clear("Season data is not available", "The list of dates could not be read. Try again later.");
    return;
  }
  if (mine !== sequence) return;
  const day = requested ?? data.default_date;
  shownDay = day ?? "";
  dateControl();
  const entry = data.days.find((d) => d.date === day);
  const fallback = data.default_date && data.default_date !== day
    ? { href: `#day/${data.default_date}`, text: `Open ${longDay(dayDate(data.default_date))}` } : null;
  const label = DAY.test(day ?? "") && isNumber(dayDate(day).getTime()) ? longDay(dayDate(day)) : "This date";
  if (!entry || entry.status === "failed") {
    clear(day ? `${label} is not available` : "No days have been built yet",
      entry ? "This date could not be built." : day ? "This date has not been built." : "", fallback);
    return;
  }
  el("nav-day").href = `#day/${day}`;
  el("title").textContent = `Loading ${label}`;
  try {
    const loaded = await loadDay(entry);
    if (mine !== sequence) return;
    render(loaded);
    document.title = `${label} | SmokeTrace`;
  } catch {
    if (mine === sequence) clear(`${label} could not be read`, "The data file is missing or did not pass its checks.", fallback);
  }
}

async function showLatest(mine) {
  clear("Loading");
  shownDay = "";
  const season = { href: "#", text: "See the season" };
  try {
    const data = parse(await read(LATEST_URL));
    if (mine !== sequence) return;
    if (!validSnapshot(data) || data.mode !== "latest") throw new Error("invalid latest");
    render(data);
    const age = Math.max(0, (Date.now() - Date.parse(data.target_at)) / 36e5);
    const since = age < 1 ? "less than an hour" : age < 48 ? plural(Math.floor(age), "hour") : plural(Math.floor(age / 24), "day");
    el("age").textContent = `${age > STALE_HOURS ? "Stale data. " : ""}Data for ${istStamp(new Date(data.target_at))} IST, ${since} old.`;
    el("age").hidden = false;
  } catch (error) {
    if (mine !== sequence) return;
    if (error.missing) clear("Latest is not available yet", "No current file has been published.", season);
    else clear("Latest could not be read", "The data file did not pass its checks or could not be loaded.", season);
  }
}

// The rule's numbers come from the default day's file. Without them the section stays hidden.
async function showRule(mine) {
  el("heat-method").hidden = true;
  try {
    const { days, default_date: date } = await loadIndex();
    const entry = days.find((d) => d.date === date && d.status !== "failed");
    if (!entry) return;
    const check = (await loadDay(entry)).heat_source_check;
    if (!check || mine !== sequence) return;
    el("heat-rule").textContent = `Heat found within ${check.radius_km} km on at least ${check.min_dates} dates `
      + `spanning at least ${check.min_span_days} days is treated as a repeated heat source, such as a kiln or a `
      + "factory. Those detections are left out of the fires, areas and counts.";
    el("heat-method").hidden = false;
  } catch {
    // The rest of the page does not depend on the data files.
  }
}

function route() {
  const mine = ++sequence;
  const hash = location.hash.slice(1);
  const view = hash === "method" || hash === "latest" ? hash : "day";
  el("app").dataset.view = view;
  el("method").hidden = view !== "method";
  el("dates").hidden = true;
  el("age").hidden = true;
  el("missing").hidden = true;
  for (const name of ["day", "latest", "method"]) {
    el(`nav-${name}`).toggleAttribute("aria-current", name === view);
    if (name === view) el(`nav-${name}`).setAttribute("aria-current", "page");
  }
  stop();
  document.title = view === "method" ? "How it works | SmokeTrace" : view === "latest" ? "Latest | SmokeTrace" : "SmokeTrace";
  if (view === "method") {
    scrollTo(0, 0);
    showRule(mine);
  } else if (view === "latest") showLatest(mine);
  else showDay(hash.startsWith("day/") ? hash.slice(4) : null, mine);
}

addEventListener("hashchange", route);
route();
