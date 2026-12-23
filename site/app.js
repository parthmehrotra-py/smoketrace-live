"use strict";

const el = (id) => document.getElementById(id);
const links = [...document.querySelectorAll("nav a")];
const pages = ["live", "replay", "research", "about"];
const defaultBox = [73.5, 27, 79, 33];
const defaultTarget = { lat: 28.6139, lon: 77.209 };
const timeLabel = (value) => value.replace("T", " ").replace(/:00(?:\.\d+)?Z$/, " UTC").replace("Z", " UTC");
const points = (number) => number.toFixed(1);
const within = (number, min, max) => Number.isFinite(number) && number >= min && number <= max;
const timestamp = (value) => typeof value === "string" && value.endsWith("Z") && Number.isFinite(Date.parse(value));
const locationValid = (value) => within(value?.lat, -90, 90) && within(value?.lon, -180, 180);
const pageSize = 15;

let map, overlay, tilesAvailable = true, request, snapshot, selected, route;
let shown = pageSize;
const buttons = new Map();
const markers = new Map();
let guide, detailsMotion;
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

const phone = window.matchMedia("(max-width: 760px)");
const localDate = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});
const localTime = (value) => localDate.format(new Date(value)) + " IST";
const clockTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit",
});
const rankLabel = (index) => String(index + 1).padStart(2, "0");
let regional = true;

function drawGuide() {
  guide?.remove();
  guide = null;
  if (!map || !selected || !snapshot || !el("distance-guide").checked) return;
  const target = snapshot.target;
  const from = [selected.lat, selected.lon];
  const to = [target.lat, target.lon];
  guide = L.polyline([from, to], {
    color: "#fff3df", opacity: .88, weight: 2, dashArray: "6 6", interactive: false,
  }).addTo(map);
  if (map.latLngToContainerPoint(from).distanceTo(map.latLngToContainerPoint(to)) > 140) {
    guide.bindTooltip(`${selected.distance_km} km`, {
      permanent: true, direction: "center", className: "distance-label",
    });
  }
}

function validSnapshot(data, mode) {
  if (data?.schema_version !== 1 || data.mode !== mode || !locationValid(data.target)) return false;
  if (mode === "live" && data.dataset_kind !== "observations") return false;
  if (mode === "replay" && data.dataset_kind !== "synthetic") return false;
  if (!["target_at", "generated_at", "window_start", "window_end"].every((key) => timestamp(data[key]))) return false;
  if (mode === "live" && !timestamp(data.stale_after)) return false;
  const bbox = data.bbox;
  if (!Array.isArray(bbox) || bbox.length !== 4) return false;
  const [west, south, east, north] = bbox;
  if (!locationValid({ lat: south, lon: west }) || !locationValid({ lat: north, lon: east })
      || west >= east || south >= north) return false;
  if (!within(data.wind?.speed_ms, 0, Number.MAX_VALUE) || !within(data.wind?.towards_deg, 0, 360)) return false;
  if (!Array.isArray(data.candidates) || data.state !== (data.candidates.length ? "active" : "quiet")) return false;
  const fire = data.sources?.fires;
  const weather = data.sources?.wind;
  if (fire?.counts?.accepted !== data.candidates.length) return false;
  if (![fire, weather].every((source) => typeof source?.provider === "string" && typeof source.product === "string"
      && typeof source.credit === "string" && timestamp(source.retrieved_at))) return false;
  if (mode === "live" && (fire.provider !== "NASA FIRMS" || weather.provider !== "Open-Meteo")) return false;
  if (mode === "replay" && (fire.provider !== "bundled synthetic" || weather.provider !== "bundled ERA5")) return false;
  const ids = new Set();
  for (const row of data.candidates) {
    if (!locationValid(row) || !timestamp(row.acquired_at) || typeof row.id !== "string" || !row.id
        || ids.has(row.id) || !within(row.total, 0, 100) || !within(row.angle_deg, 0, 180)
        || !within(row.distance_km, 0, Number.MAX_VALUE) || !within(row.frp_mw, 0, Number.MAX_VALUE)
        || !within(row.elapsed_hours, 0, Number.MAX_VALUE)
        || !(row.travel_hours === null || within(row.travel_hours, 0, Number.MAX_VALUE))
        || !within(row.points?.plume, 0, 50) || !within(row.points?.alignment, 0, 30)
        || !within(row.points?.timing, 0, 20) || !within(row.concentration_raw, 0, Number.MAX_VALUE)) return false;
    ids.add(row.id);
  }
  return true;
}

function mapBounds() {
  const [west, south, east, north] = snapshot?.bbox ?? defaultBox;
  return [[south, west], [north, east]];
}

function frameMap(animate = false) {
  if (!map || el("workspace").hidden) return;
  map.stop();
  map.invalidateSize({ animate: false, pan: false });
  const close = selected && !regional;
  const bounds = close ? [[selected.lat, selected.lon], [snapshot.target.lat, snapshot.target.lon]] : mapBounds();
  const { x, y } = map.getSize();
  const margin = Math.min(x * .22, 180);
  const bottom = el("explanation").offsetHeight + 56;
  const options = {
    paddingTopLeft: [margin, Math.min(180, y * .32)],
    paddingBottomRight: [margin, Math.min(bottom, y * .62)],
    maxZoom: 12, animate: false,
  };
  if (animate && !reduceMotion.matches) {
    map.flyToBounds(bounds, { ...options, animate: true, duration: .55 });
  } else {
    map.fitBounds(bounds, options);
  }
}

function resetMap() {
  regional = true;
  frameMap();
}

function initMap() {
  if (map) return;
  if (!window.L) {
    el("map").textContent = "Map unavailable. Use the ranked detection list.";
    el("reset-map").disabled = true;
    return;
  }
  map = L.map("map", {
    scrollWheelZoom: false, zoomSnap: .25, zoomControl: false, fadeAnimation: false, maxZoom: 17,
    attributionControl: false,
  });
  L.control.attribution({ prefix: false, position: "bottomleft" }).addTo(map);
  L.control.zoom({ position: "bottomleft" }).addTo(map);
  new ResizeObserver(() => frameMap()).observe(el("map"));
  const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
    maxZoom: 17,
  });
  tiles.on("tileerror", () => {
    tilesAvailable = false;
    el("tile-status").textContent = "Some basemap tiles could not load.";
  });
  tiles.on("loading", () => {
    tilesAvailable = true;
    el("tile-status").textContent = "";
  });
  tiles.addTo(map);
  L.control.scale({ imperial: false, position: "bottomright" }).addTo(map);
  overlay = L.layerGroup().addTo(map);
  map.on("zoomend", drawGuide);
}

function drawMap() {
  initMap();
  if (!overlay) return;
  overlay.clearLayers();
  markers.clear();
  L.rectangle(mapBounds(), { color: "#a5c3ff", weight: 1, fillOpacity: 0, dashArray: "5 5", interactive: false })
    .addTo(overlay);
  const target = snapshot?.target ?? defaultTarget;
  L.circleMarker([target.lat, target.lon], { radius: 6, color: "#d9e6ff", weight: 2,
    fillColor: "#5b8def", fillOpacity: 1 })
    .bindTooltip("Delhi", { permanent: true, direction: "right", className: "map-label" }).addTo(overlay);
  snapshot?.candidates.forEach((row, index) => {
    const marker = L.marker([row.lat, row.lon], {
      icon: L.divIcon({ className: "detection-marker", iconSize: [24, 24] }),
      autoPanOnFocus: false,
    }).addTo(overlay);
    const element = marker.getElement();
    element.setAttribute("aria-label", `Select detection ${index + 1}`);
    const activate = () => select(row, true);
    const preview = () => {
      if (row === selected) return;
      buttons.get(row.id)?.classList.add("preview");
      marker.bindTooltip(`Fire ${rankLabel(index)} · ${row.distance_km} km · ${points(row.total)}/100`, {
        direction: "top", offset: [0, -8], className: "fire-label",
      }).openTooltip();
    };
    const clear = () => {
      buttons.get(row.id)?.classList.remove("preview");
      if (row !== selected) marker.unbindTooltip();
    };
    marker.on("mouseover", preview).on("mouseout", clear);
    element.addEventListener("focus", preview);
    element.addEventListener("blur", clear);
    marker.on("click", activate);
    element.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        activate();
      }
    });
    markers.set(row.id, marker);
  });
  el("tile-status").textContent = tilesAvailable ? "" : "Some basemap tiles could not load.";
  resetMap();
}

function listReveal(button) {
  const list = el("ranked");
  const top = button.getBoundingClientRect().top - list.getBoundingClientRect().top;
  if (top < 0 || top + button.offsetHeight > list.clientHeight) {
    list.scrollTop += top - (list.clientHeight - button.offsetHeight) / 2;
  }
}

function setList(open, focus = true) {
  el("candidates").hidden = !open;
  el("toggle-list").setAttribute("aria-expanded", String(open));
  if (open && selected) listReveal(buttons.get(selected.id));
  document.querySelector(".canvas").inert = open && phone.matches;
  if (!open) {
    for (const marker of markers.values()) marker.getElement().classList.remove("preview");
  }
  if (focus) el(open ? "candidates" : "toggle-list").focus({ preventScroll: true });
}

function drawList() {
  const list = el("ranked");
  list.replaceChildren();
  buttons.clear();
  const rows = snapshot?.candidates ?? [];
  el("more").hidden = rows.length <= shown;
  el("toggle-list").hidden = !rows.length;
  el("count").textContent = rows.length === 1 ? "1 detection" : `All ${rows.length} detections`;
  rows.slice(0, shown).forEach((row, index) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    const name = document.createElement("span");
    const distance = document.createElement("small");
    const score = document.createElement("strong");
    const bar = document.createElement("span");
    bar.className = "factor-track";
    bar.style.setProperty("--fill", row.total + "%");
    button.type = "button";
    button.className = "candidate";
    button.setAttribute("aria-pressed", String(selected?.id === row.id));
    button.setAttribute("aria-label", `Fire ${index + 1}, ${row.distance_km} km from Delhi, ${points(row.total)} points`);
    name.textContent = "Fire " + rankLabel(index);
    distance.textContent = `${row.distance_km} km from Delhi`;
    score.textContent = points(row.total);
    button.append(name, score, distance, bar);
    const highlight = (active) => markers.get(row.id)?.getElement().classList.toggle("preview", active);
    button.addEventListener("mouseenter", () => highlight(true));
    button.addEventListener("mouseleave", () => highlight(false));
    button.addEventListener("focus", () => highlight(true));
    button.addEventListener("blur", () => highlight(false));
    button.addEventListener("click", () => {
      highlight(false);
      if (phone.matches) setList(false);
      select(row, true);
    });
    buttons.set(row.id, button);
    item.append(button);
    list.append(item);
  });
}

function select(row, animate) {
  buttons.get(selected?.id)?.setAttribute("aria-pressed", "false");
  const old = markers.get(selected?.id);
  old?.unbindTooltip();
  old?.getElement().classList.remove("selected");
  selected = row;
  el("distance-guide").disabled = !row || !map;
  el("explanation").hidden = !row;
  if (!row) {
    drawGuide();
    return;
  }
  const index = snapshot.candidates.indexOf(row);
  if (index >= shown) {
    shown = Math.ceil((index + 1) / pageSize) * pageSize;
    drawList();
  }
  const button = buttons.get(row.id);
  button.setAttribute("aria-pressed", "true");
  if (!el("candidates").hidden) listReveal(button);
  const marker = markers.get(row.id);
  marker?.getElement().classList.add("selected");
  marker?.unbindTooltip().bindTooltip(`Fire ${rankLabel(index)} · ${clockTime.format(new Date(row.acquired_at))} IST`, {
    permanent: true, direction: "top", offset: [0, -10], className: "fire-label", opacity: 1,
  });
  el("previous").disabled = index === 0;
  el("next").disabled = index === snapshot.candidates.length - 1;
  el("distance").textContent = `${row.distance_km} km from Delhi`;
  let alignment = "Wind points almost directly toward Delhi.";
  if (snapshot.wind.speed_ms === 0) alignment = "Winds are calm.";
  else if (row.angle_deg >= 90) alignment = "Wind points across or away from Delhi.";
  else if (row.angle_deg > 30) alignment = "Wind passes well to the side of Delhi.";
  else if (row.angle_deg > 5) alignment = "Wind points roughly toward Delhi.";
  el("alignment").textContent = alignment;
  el("travel").textContent = row.travel_hours === null ? "Travel time is unavailable." :
    `Estimated travel time ${row.travel_hours} h`;
  regional = false;
  el("detail-rank").textContent = rankLabel(index);
  frameMap(animate);
  drawGuide();
  const maximum = document.createElement("small");
  maximum.textContent = " / 100";
  el("total").replaceChildren(points(row.total), maximum);

  el("observation").textContent = `${row.lat.toFixed(3)}°, ${row.lon.toFixed(3)}° · ${localTime(row.acquired_at)} · ${row.frp_mw} MW fire radiative power`;
  el("factors").replaceChildren();
  for (const [key, label, limit] of [["plume", "Plume concentration", 50], ["alignment", "Wind alignment", 30],
    ["timing", "Travel-time consistency", 20]]) {
    const term = document.createElement("dt");
    const value = document.createElement("dd");
    term.textContent = label;
    value.textContent = `${points(row.points[key])} / ${limit}`;
    const bar = document.createElement("div");
    bar.className = "factor-track";
    bar.setAttribute("aria-hidden", "true");
    bar.style.setProperty("--fill", `${100 * row.points[key] / limit}%`);
    const factor = document.createElement("div");
    value.append(bar);
    factor.append(term, value);
    el("factors").append(factor);
  }
  el("geometry").textContent = `${row.angle_deg.toFixed(1)}° off the wind axis · ${row.elapsed_hours} h since detection at the target hour.`;
  el("normalization").hidden = !snapshot.candidates.every((item) => item.concentration_raw === row.concentration_raw);
  detailsMotion?.stop();
  if (window.Motion && !reduceMotion.matches) {
    detailsMotion = Motion.animate("#explanation .identity, #explanation .reason", {
      opacity: [.65, 1], transform: ["translateY(4px)", "translateY(0px)"],
    }, { duration: .22, ease: "easeOut" });
  }
}

function setStatus(state, label) {
  el("status").dataset.state = state;
  if (el("status").textContent !== label) el("status").textContent = label;
}

function refreshStatus() {
  if (!snapshot || el("workspace").hidden) return;
  if (route === "live" && Date.now() >= Date.parse(snapshot.stale_after)) setStatus("stale", "Stale snapshot");
  else if (route === "replay") setStatus("active", "Synthetic detections");
  else if (snapshot.state === "quiet") setStatus("quiet", "Quiet window");
  else setStatus("active", "Current snapshot");
}

function showEmpty(message, offerReplay) {
  const panel = el("empty");
  panel.replaceChildren();
  panel.hidden = !message;
  if (!message) return;
  const text = document.createElement("p");
  text.textContent = message;
  panel.append(text);
  if (offerReplay) {
    const link = document.createElement("a");
    link.href = "#replay";
    link.textContent = "Open historical Replay";
    panel.append(link);
  }
}

function render(data, error) {
  snapshot = data;
  select(null);
  shown = pageSize;
  drawMap();
  drawList();
  if (!data) {
    const invalid = error === "invalid";
    const message = invalid ? "Snapshot format is invalid or unsupported." : "No snapshot is currently available.";
    setStatus(error, invalid ? "Invalid snapshot" : "Snapshot unavailable");
    el("summary").textContent = "";
    el("health-content").textContent = `${message} No source timings are available.`;
    el("sources").textContent = "";
    showEmpty(message, route === "live");
    return;
  }
  refreshStatus();
  const wind = data.wind;
  el("wind-inset").hidden = false;
  el("wind-source").textContent = route === "replay" ? "ERA5 wind at 10 m" : "Modelled wind at 10 m";
  el("wind-bearing").textContent = wind.speed_ms ? "↑" : "·";
  el("wind-bearing").style.transform = `rotate(${wind.towards_deg}deg)`;
  const compass = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
  const direction = compass[Math.round(wind.towards_deg / 22.5) % 16];
  el("wind-value").textContent = wind.speed_ms ? `${wind.speed_ms} m/s toward ${direction}` : "Calm";
  el("wind-value").title = wind.speed_ms ? `Toward ${wind.towards_deg}°` : "";
  el("summary").textContent = localTime(data.target_at);
  const windowLabel = document.createElement("span");
  windowLabel.textContent = `Observation window ${timeLabel(data.window_start)} to ${timeLabel(data.window_end)}`;
  const windCredit = data.sources.wind.credit.replace("Meteorological FROM converted to TOWARDS.", "Wind direction converted from origin to destination.");
  el("sources").replaceChildren(windowLabel, `${data.sources.fires.credit} · ${windCredit}`);
  el("health-content").textContent = `Snapshot generated ${timeLabel(data.generated_at)}. ${data.sources.fires.provider} checked ${timeLabel(data.sources.fires.retrieved_at)}. ${data.sources.wind.provider} checked ${timeLabel(data.sources.wind.retrieved_at)}.`;
  showEmpty(data.state === "quiet" ? "No valid detections were returned in this window. The source can miss fires between overpasses or under cloud cover." : "", true);
  if (data.candidates.length) select(data.candidates[0], false);
}

async function readHealth(pending) {
  try {
    const signal = AbortSignal.any([pending.signal, AbortSignal.timeout(5000)]);
    const response = await fetch("./data/health.json", { signal, cache: "no-cache" });
    if (!response.ok) return;
    const health = await response.json();
    if (request !== pending || route !== "live" || health?.schema_version !== 1) return;
    const last = health.latest_attempt;
    if (!timestamp(last?.finished_at) || !["success", "failed"].includes(last.outcome)
        || !within(last.duration_ms, 0, Number.MAX_VALUE) || !Array.isArray(health.recent_attempts)) return;
    const panel = el("health-content");
    const note = document.createElement("p");
    if (health.last_success?.snapshot_id !== snapshot?.snapshot_id) {
      note.textContent = "The reported health and displayed snapshot do not match.";
      panel.append(note);
      return;
    }
    if (!health.last_success && last.outcome === "failed") {
      el("summary").textContent = "No valid Live snapshot yet.";
      showEmpty("The latest processing attempt failed before any snapshot could be published.", true);
    }
    note.textContent = `Latest reported attempt ${timeLabel(last.finished_at)} · ${last.outcome === "success"
      ? "built successfully" : "failed"} · ${(last.duration_ms / 1000).toFixed(1)} s.`;
    if (typeof last.run_url === "string"
        && /^https:\/\/github\.com\/[A-Za-z0-9_-]+\/[A-Za-z0-9_.-]+\/actions\/runs\/[0-9]+$/.test(last.run_url)) {
      const link = document.createElement("a");
      link.href = last.run_url;
      link.textContent = "View workflow run";
      note.append(" ", link);
    }
    panel.append(note);
    const labels = { ok: "available", empty: "no detections", unavailable: "unavailable",
      invalid: "invalid response", unattempted: "not attempted" };
    const sources = document.createElement("p");
    sources.textContent = `FIRMS ${labels[last.sources?.firms] ?? "unknown"} · Open-Meteo ${labels[last.sources?.open_meteo] ?? "unknown"}.`;
    panel.append(sources);
    if (last.counts && ["received", "accepted", "invalid"].every((key) => Number.isInteger(last.counts[key]))) {
      const counts = document.createElement("p");
      counts.textContent = `${last.counts.accepted} accepted of ${last.counts.received} received · ${last.counts.invalid} invalid.`;
      panel.append(counts);
    }
    if (health.recent_attempts.length) {
      const history = document.createElement("p");
      const successes = health.recent_attempts.filter((item) => item?.outcome === "success").length;
      history.textContent = `${successes} successful builds in ${health.recent_attempts.length} reported attempts.`;
      panel.append(history);
    }
  } catch {
    // Snapshot results and source timestamps remain visible if health is unavailable.
  }
}

async function readResearch() {
  const host = el("research-results");
  if (host.childElementCount) return;
  const heading = document.createElement("h2");
  heading.textContent = "Matched-day correlations";
  host.append(heading);
  try {
    const response = await fetch("./data/research.json", { signal: AbortSignal.timeout(5000) });
    if (!response.ok) throw new Error("Results unavailable");
    const report = await response.json();
    if (report.schema_version !== 1 || report.status !== "preliminary_measured_comparison") throw new Error("Invalid results");
    const table = document.createElement("table");
    table.className = "study-table";
    const header = table.createTHead().insertRow();
    for (const label of ["Period", "n", "Fire count", "Total FRP", "Transport"]) {
      const cell = document.createElement("th");
      cell.scope = "col";
      cell.textContent = label;
      header.append(cell);
    }
    const periodLabels = { nov2024: "Nov 2024", jul2025: "Jul 2025", nov2025: "Nov 2025" };
    const rows = report.periods.map((period) => [periodLabels[period.id], report.episodes[period.id]]);
    rows.push(["Pooled", report.pooled_descriptive]);
    const body = table.createTBody();
    for (const [label, summary] of rows) {
      const row = body.insertRow();
      const period = document.createElement("th");
      period.scope = "row";
      period.textContent = label;
      row.append(period);
      row.insertCell().textContent = String(summary.matched_days);
      for (const key of ["fire_count", "total_frp_mw", "transport_relative"]) {
        const { pearson, spearman } = summary.statistics[key];
        row.insertCell().textContent = Number.isFinite(pearson) && Number.isFinite(spearman)
          ? `${pearson.toFixed(2)} / ${spearman.toFixed(2)}` : "—";
      }
    }
    const caption = table.createCaption();
    caption.textContent = "Pearson r / Spearman ρ. n counts matched UTC days.";
    const coverage = document.createElement("p");
    coverage.textContent = "November 2024 had no ITO files in the selected archive. July 2025 had 9 matched days and November 2025 had 7.";
    host.append(table, coverage);
  } catch {
    const message = document.createElement("p");
    message.textContent = "The evaluation summary is unavailable.";
    host.append(message);
  }
}

async function navigate() {
  const hash = window.location.hash.slice(1);
  const next = pages.includes(hash) ? hash : "live";
  request?.abort();
  map?.stop();
  window.scrollTo(0, 0);
  route = next;
  for (const link of links) {
    if (link.hash === `#${next}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  el("research").hidden = next !== "research";
  el("about").hidden = next !== "about";
  el("workspace").hidden = next === "research" || next === "about";
  document.querySelector(".skip").hidden = el("workspace").hidden;
  if (el("workspace").hidden) {
    el("health-content").textContent = "Open Live or Replay to see its source timestamps.";
    if (next === "research") readResearch();
    return;
  }
  const pending = new AbortController();
  request = pending;
  const live = next === "live";
  el("view-title").textContent = live ? "Delhi" : "Delhi replay";
  el("sources").textContent = "";
  setList(false, false);
  setDetails(false);
  setStatus("loading", "Loading");
  el("summary").textContent = "";
  el("wind-inset").hidden = true;
  el("health-content").textContent = "Waiting for snapshot.";
  select(null);
  showEmpty("", false);
  snapshot = null;
  drawList();
  drawMap();
  const timeout = window.setTimeout(() => pending.abort("timeout"), 10_000);
  try {
    const response = await fetch(live ? "./data/latest.json" : "./data/replay/delhi-2024-era5-v1.json",
      { signal: pending.signal, cache: "no-cache" });
    if (!response.ok) throw new Error("unavailable");
    const data = await response.json();
    if (request !== pending || route !== next) return;
    if (!validSnapshot(data, next)) render(null, "invalid");
    else render(data);
  } catch (error) {
    if (request === pending && route === next) render(null, error instanceof SyntaxError ? "invalid" : "unavailable");
  } finally {
    window.clearTimeout(timeout);
  }
  if (live && request === pending && route === next) readHealth(pending);
}

function setDetails(open) {
  el("breakdown").hidden = !open;
  el("details-toggle").setAttribute("aria-expanded", String(open));
  el("details-toggle").textContent = open ? "Hide details" : "View details";
}

phone.addEventListener("change", () => setList(!el("candidates").hidden, false));

function step(direction) {
  if (!selected) return;
  const row = snapshot.candidates[snapshot.candidates.indexOf(selected) + direction];
  if (row) select(row, true);
}

el("toggle-list").addEventListener("click", () => setList(el("candidates").hidden));
el("close-list").addEventListener("click", () => setList(false));
el("previous").addEventListener("click", () => step(-1));
el("next").addEventListener("click", () => step(1));
el("details-toggle").addEventListener("click", () => {
  setDetails(el("breakdown").hidden);
  frameMap();
});
let touchStart;
const strip = document.querySelector(".fire-strip");
strip.addEventListener("touchstart", (event) => {
  touchStart = event.touches.length === 1 ? event.touches[0] : null;
}, { passive: true });
strip.addEventListener("touchend", (event) => {
  if (!touchStart) return;
  const dx = event.changedTouches[0].clientX - touchStart.clientX;
  const dy = event.changedTouches[0].clientY - touchStart.clientY;
  if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 2) step(dx < 0 ? 1 : -1);
  touchStart = null;
});
el("reset-map").addEventListener("click", resetMap);
el("distance-guide").addEventListener("change", drawGuide);
document.addEventListener("keydown", (event) => {
  const health = document.querySelector(".health");
  if (event.key !== "Escape") return;
  if (!health.open && !el("candidates").hidden) setList(false);
  else if (!health.open && !el("breakdown").hidden) {
    setDetails(false);
    el("details-toggle").focus();
    frameMap();
  } else if (health.open) {
    health.open = false;
    health.querySelector("summary").focus();
  }
});
document.addEventListener("click", (event) => {
  if (!event.target.closest(".health")) document.querySelector(".health").open = false;
});
el("more").addEventListener("click", () => {
  const next = snapshot.candidates[shown];
  shown += pageSize;
  drawList();
  buttons.get(next.id)?.focus();
});
document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  if (selected) setList(true);
  else el("map").focus();
});
window.addEventListener("hashchange", navigate);
window.setInterval(refreshStatus, 30_000);
navigate();
