// Draws one validated snapshot: paths, fires and wind. All values come from the file.
// Three layers: a MapLibre basemap, canvases for the data, and a second MapLibre map holding only
// labels. A slider step then redraws one canvas and never repaints the basemap.
// Every colour the map and canvases use. The page's own colours are in style.css.
const THEMES = {
  light: {
    land: "#e9ebea", wood: "#dbe2dc", urban: "#dcdedf", water: "#bfd2dc", river: "#a9c4d2", road: "#ffffff",
    state: "#8c989f", nation: "#74828a", shadow: "#7b8890", highlight: "#ffffff", accent: "#9aa5ab",
    stateName: "#5f6d76", placeName: "#51606a", halo: "#f3f5f4",
    air: "#1d4f6e", fire: "#c62a12", other: "#8d8279", ink: "#17232b", delhiRing: "#ffffff",
    ring: "#ffffff", head: "#ffffff", spread: [0.013, 0.026], wind: "rgba(70,105,126,.34)",
  },
  dark: {
    land: "#1b2226", wood: "#1d2826", urban: "#232b30", water: "#22384a", river: "#2c4a5e", road: "#323d44",
    state: "#5d6a72", nation: "#7d8b94", shadow: "#0d1215", highlight: "#39454c", accent: "#0f1518",
    stateName: "#aab6be", placeName: "#aab6be", halo: "#161c20",
    air: "#7db4d6", fire: "#f0604a", other: "#9d948c", ink: "#e4e9ec", delhiRing: "#161c20",
    ring: "#1b2226", head: "#1b2226", spread: [0.045, 0.09], tint: 0.4, wind: "rgba(150,185,205,.22)",
  },
};
const DELHI = [77.209, 28.6139];
const GLYPHS = "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf";
const OSM = { type: "vector", url: "https://tiles.openfreemap.org/planet" };
const TEXT = ["Noto Sans Regular"];
const NAME = ["coalesce", ["get", "name_en"], ["get", "name:en"], ["get", "name:latin"], ""];

const lonLat = ([lat, lon]) => [lon, lat];
const base = (id, type, layer, paint, more = {}) => ({ id, type, source: "osm", "source-layer": layer, paint, ...more });
const cls = (...names) => ["match", ["get", "class"], names, true, false];

function style(c) {
  const undisputed = (level) => ["all", ["==", ["get", "admin_level"], level],
    ["!=", ["get", "disputed"], 1], ["!=", ["get", "maritime"], 1]];
  return {
    version: 8,
    transition: { duration: 0 },
    sources: {
      osm: OSM,
      dem: {
        type: "raster-dem", tiles: ["https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"],
        tileSize: 256, maxzoom: 11, encoding: "terrarium",
        attribution: '<a href="https://github.com/tilezen/joerd/blob/master/docs/attribution.md">Terrain Tiles</a>',
      },
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": c.land } },
      base("wood", "fill", "landcover", { "fill-color": c.wood, "fill-opacity": 0.7 }, { filter: cls("wood") }),
      base("urban", "fill", "landuse", { "fill-color": c.urban }, { filter: cls("residential") }),
      { id: "relief", type: "hillshade", source: "dem", paint: {
        "hillshade-exaggeration": 0.38, "hillshade-shadow-color": c.shadow,
        "hillshade-highlight-color": c.highlight, "hillshade-accent-color": c.accent,
      } },
      base("water", "fill", "water", { "fill-color": c.water }),
      base("river", "line", "waterway", {
        "line-color": c.river, "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.8, 9, 2],
      }, { filter: cls("river", "canal") }),
      base("road", "line", "transportation", {
        "line-color": c.road, "line-width": ["interpolate", ["linear"], ["zoom"], 5, 0.8, 10, 3],
      }, { filter: cls("motorway", "trunk") }),
      base("state", "line", "boundary", { "line-color": c.state, "line-width": 1, "line-dasharray": [4, 2] },
        { filter: undisputed(4) }),
      base("nation", "line", "boundary", { "line-color": c.nation, "line-width": 1.4 },
        { filter: [...undisputed(2), ["!", ["has", "claimed_by"]]] }),
    ],
  };
}

function labelStyle(c) {
  const halo = { "text-halo-color": c.halo, "text-halo-width": 1.6 };
  return {
    version: 8,
    transition: { duration: 0 },
    glyphs: GLYPHS,
    sources: { osm: OSM, delhi: { type: "geojson", data: { type: "Point", coordinates: DELHI } } },
    layers: [
      base("state-name", "symbol", "place", { "text-color": c.stateName, ...halo }, {
        filter: cls("state"), maxzoom: 8,
        layout: { "text-field": NAME, "text-font": TEXT, "text-size": 14, "text-letter-spacing": 0.12 },
      }),
      base("places", "symbol", "place", { "text-color": c.placeName, ...halo }, {
        minzoom: 6, filter: ["all", cls("city", "town"), ["!", ["in", NAME, ["literal", ["Delhi", "New Delhi"]]]]],
        layout: { "text-field": NAME, "text-font": TEXT, "text-size": 12 },
      }),
      { id: "delhi-point", type: "circle", source: "delhi", paint: {
        "circle-radius": 7, "circle-color": c.ink, "circle-stroke-color": c.delhiRing, "circle-stroke-width": 2,
      } },
      { id: "delhi-name", type: "symbol", source: "delhi", layout: {
        "text-field": "Delhi", "text-font": ["Noto Sans Bold"], "text-size": 20, "text-anchor": "left",
        "text-offset": [0.7, 0], "text-allow-overlap": true,
      }, paint: { "text-color": c.ink, ...halo, "text-halo-width": 2 } },
    ],
  };
}

export function createMap(container, air, canvas, labels, note, dark) {
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let map, over, data = null, hours = 24, selected = new Set();
  let colour = THEMES[dark ? "dark" : "light"];

  const say = (text) => { note.textContent = text; note.hidden = false; };
  try {
    const gl = window.maplibregl;
    gl.setWorkerUrl(new URL("./vendor/maplibre/maplibre-gl-csp-worker.js", import.meta.url).href);
    map = new gl.Map({
      container, style: style(colour), attributionControl: false, dragRotate: false, pitchWithRotate: false,
      touchPitch: false, fadeDuration: 0, maxZoom: 11, maxBounds: [[71.5, 26], [81, 32.6]],
      bounds: [[74, 28], [78.1, 31.75]], cooperativeGestures: matchMedia("(pointer: coarse)").matches,
    });
    map.touchZoomRotate.disableRotation();
    over = new gl.Map({
      container: labels, style: labelStyle(colour), interactive: false, attributionControl: false, fadeDuration: 0,
      center: map.getCenter(), zoom: map.getZoom(),
    });
    map.addControl(new gl.NavigationControl({ showCompass: false }), "top-right");
    map.addControl(new gl.ScaleControl({ maxWidth: 112 }), "bottom-left");
    map.addControl(new gl.AttributionControl({ compact: false }), "bottom-right");
  } catch {
    container.replaceChildren();
    say("The map could not start in this browser. The date, finding, time and list still work.");
    return { show() {}, setTime() {}, select() {}, theme() {} };
  }

  const ink = air.getContext("2d");
  const mask = document.createElement("canvas"), shade = mask.getContext("2d");

  // Wind lines: a drawing of the file's wind field, moving for a few seconds after a change.
  const pen = canvas.getContext("2d");
  let width = 0, height = 0, particles = [], until = 0, frame = 0, last = 0;
  const born = () => ({ x: Math.random() * width, y: Math.random() * height, age: Math.random() * 90 });
  const mercator = (lat) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));

  function windAt() {
    const { lats, lons, times, u, v } = data.wind_field;
    const step = (times.length - 1) / 48;
    const index = Math.round((48 - hours) * step);
    const clamp = (value, list) => Math.min(list.length - 1.001, Math.max(0, value - list[0]));
    return (lat, lon) => {
      const y = clamp(lat, lats), x = clamp(lon, lons), a = y | 0, b = x | 0, dy = y - a, dx = x - b;
      const at = a * lons.length + b;
      const mix = (grid) => grid[at] * (1 - dy) * (1 - dx) + grid[at + 1] * (1 - dy) * dx
        + grid[at + lons.length] * dy * (1 - dx) + grid[at + lons.length + 1] * dy * dx;
      return [mix(u[index]), mix(v[index])];
    };
  }

  function projector() {
    const bounds = map.getBounds(), west = bounds.getWest(), east = bounds.getEast();
    const top = mercator(bounds.getNorth()), bottom = mercator(bounds.getSouth());
    const wind = windAt();
    return (x, y) => {
      const lat = (Math.atan(Math.sinh(top + ((bottom - top) * y) / height)) * 180) / Math.PI;
      return wind(lat, west + ((east - west) * x) / width);
    };
  }

  function moveStep() {
    const wind = projector();
    pen.globalCompositeOperation = "destination-out";
    pen.fillStyle = "rgba(0,0,0,.04)";
    pen.fillRect(0, 0, width, height);
    pen.globalCompositeOperation = "source-over";
    pen.beginPath();
    for (const p of particles) {
      const [u, v] = wind(p.x, p.y);
      pen.moveTo(p.x, p.y);
      p.x += u * 0.22;
      p.y -= v * 0.22;
      pen.lineTo(p.x, p.y);
      if (++p.age > 110 || p.x < 0 || p.y < 0 || p.x > width || p.y > height) Object.assign(p, born(), { age: 0 });
    }
    pen.stroke();
  }

  function stillLines() {
    const wind = projector();
    pen.clearRect(0, 0, width, height);
    pen.beginPath();
    // A fixed lattice, so still lines do not jump between redraws.
    for (let top = 16; top < height; top += 36) {
      for (let left = 16; left < width; left += 36) {
        let x = left, y = top;
        pen.moveTo(x, y);
        for (let i = 0; i < 6; i += 1) {
          const [u, v] = wind(x, y);
          x += u * 1.1;
          y -= v * 1.1;
          pen.lineTo(x, y);
        }
      }
    }
    pen.stroke();
  }

  function loop(now) {
    frame = 0;
    if (!data || reduced.matches || now > until || map.isMoving()) return;
    if (now - last > 30) { last = now; moveStep(); }
    frame = requestAnimationFrame(loop);
  }

  function wind() {
    if (!data || !width) { pen.clearRect(0, 0, width, height); return; }
    if (reduced.matches) { stillLines(); return; }
    until = performance.now() + 4500;
    if (!frame) frame = requestAnimationFrame(loop);
  }

  function fit(element, context) {
    const box = element.getBoundingClientRect(), ratio = Math.min(devicePixelRatio || 1, 2);
    element.width = box.width * ratio;
    element.height = box.height * ratio;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    return box;
  }

  function size() {
    fit(air, ink);
    ({ width, height } = fit(canvas, pen));
    pen.strokeStyle = colour.wind;
    pen.lineWidth = 1;
    particles = Array.from({ length: Math.min(1000, (width * height) / 700) | 0 }, born);
    draw();
    wind();
  }

  function trace(points, context = ink) {
    points.forEach((point, i) => {
      const { x, y } = map.project(lonLat(point));
      if (i) context.lineTo(x, y);
      else context.moveTo(x, y);
    });
  }

  // The range of possible paths: every path, wide and faint, so that overlaps darken. Where the theme
  // has a tint, the strokes only build up coverage on a second canvas, which is then filled with one
  // colour. Stacking very faint strokes directly would round to other hues on a dark map.
  function band(slices, zoom) {
    const wide = Math.min(40, 8 * 2 ** ((zoom - 5) * 0.77));
    const target = colour.tint ? shade : ink;
    if (colour.tint) {
      mask.width = air.width;
      mask.height = air.height;
      shade.setTransform(ink.getTransform());
      shade.lineCap = shade.lineJoin = "round";
    }
    target.strokeStyle = colour.air;
    for (const [spread, alpha] of [[1.6, colour.spread[0]], [0.8, colour.spread[1]]]) {
      target.lineWidth = wide * spread;
      target.globalAlpha = alpha;
      for (const { points } of slices) {
        if (points.length < 2) continue;
        target.beginPath();
        trace(points, target);
        target.stroke();
      }
    }
    // A hidden map has no size, and an empty canvas cannot be drawn.
    if (!colour.tint || !mask.width || !mask.height) return;
    shade.resetTransform();
    shade.globalCompositeOperation = "source-in";
    shade.globalAlpha = 1;
    shade.fillStyle = colour.air;
    shade.fillRect(0, 0, mask.width, mask.height);
    ink.save();
    ink.resetTransform();
    ink.globalAlpha = colour.tint;
    ink.drawImage(mask, 0, 0);
    ink.restore();
  }

  function circle(x, y, radius) {
    ink.moveTo(x + radius, y);
    ink.arc(x, y, radius, 0, 2 * Math.PI);
  }

  function dot(x, y, radius, fill, stroke, line) {
    ink.beginPath();
    circle(x, y, radius);
    ink.fillStyle = fill;
    ink.fill();
    if (line) {
      ink.strokeStyle = stroke;
      ink.lineWidth = line;
      ink.stroke();
    }
  }

  function draw() {
    ink.clearRect(0, 0, air.width, air.height);
    delete container.dataset.drawn;
    if (!data) return;
    container.dataset.drawn = String(hours);
    const zoom = map.getZoom();
    // Smaller dots on a small map, so that dense days stay readable.
    const scale = Math.min(1, Math.max(0.6, (zoom - 4) / 2.5));
    const slices = data.paths.map((p) => ({ central: p.central, points: p.points.slice(0, hours + 1), path: p }));
    ink.lineCap = ink.lineJoin = "round";

    band(slices, zoom);

    // Repeated heat sources are left out of the fires: hollow squares that the time never lights.
    const side = 7 * scale;
    ink.globalAlpha = 1;
    ink.strokeStyle = colour.other;
    ink.lineWidth = 1.2;
    for (const source of data.heat_sources ?? []) {
      const { x, y } = map.project([source.lon, source.lat]);
      ink.strokeRect(x - side / 2, y - side / 2, side, side);
    }

    const fires = data.fires.map((fire, id) => ({ fire, sel: selected.has(id), ...map.project([fire.lon, fire.lat]) }));
    const near = (f) => f.fire.models_passing.length >= 2;
    const lit = (f) => f.sel || Math.abs(f.fire.closest_lag_h - hours) <= 3;
    const batch = (list, radius, colour, alpha) => {
      ink.beginPath();
      for (const f of list) circle(f.x, f.y, radius * scale);
      ink.globalAlpha = alpha;
      ink.fillStyle = colour;
      ink.fill();
    };
    batch(fires.filter((f) => !near(f)), 2, colour.other, 0.8);
    ink.globalAlpha = 1;
    for (const f of fires) if (!near(f) && f.sel) dot(f.x, f.y, 4, colour.other, colour.ink, 1.5);

    ink.globalAlpha = 1;
    ink.strokeStyle = colour.air;
    ink.lineWidth = 2.4;
    for (const { central, points } of slices) {
      if (!central || points.length < 2) continue;
      ink.beginPath();
      trace(points);
      ink.stroke();
    }

    batch(fires.filter((f) => near(f) && !lit(f)), 3, colour.fire, 0.4);
    ink.globalAlpha = 0.95;
    for (const f of fires) {
      if (near(f) && lit(f)) {
        dot(f.x, f.y, (3.4 + 0.8 * Math.sqrt(f.fire.frp_mw)) * scale, colour.fire, f.sel ? colour.ink : colour.ring, f.sel ? 2 : 1);
      }
    }
    ink.globalAlpha = 1;
    for (const { central, path } of slices) {
      if (!central || hours >= path.points.length) continue;
      const { x, y } = map.project(lonLat(path.points[hours]));
      dot(x, y, 6, colour.head, colour.air, 2.4);
    }
  }

  function frameData() {
    if (!data) return;
    const bounds = new window.maplibregl.LngLatBounds(DELHI, DELHI);
    for (const path of data.paths) if (path.central) for (const point of path.points) bounds.extend(lonLat(point));
    for (const fire of data.fires) if (fire.supported) bounds.extend([fire.lon, fire.lat]);
    map.fitBounds(bounds, { padding: Math.min(48, container.clientWidth / 10), animate: false });
  }

  // A style takes paint changes only once loaded. A theme chosen before that is applied on load.
  const loaded = new Set();
  function paint(target, { layers }) {
    if (!loaded.has(target)) return;
    for (const layer of layers) {
      for (const [property, value] of Object.entries(layer.paint)) {
        if (property.endsWith("color")) target.setPaintProperty(layer.id, property, value);
      }
    }
  }
  const repaint = () => { paint(map, style(colour)); paint(over, labelStyle(colour)); };
  for (const target of [map, over]) target.on("style.load", () => { loaded.add(target); repaint(); });

  const complain = () => say("Some of the background map could not load. Paths, fires and the list still work.");
  map.on("error", complain);
  over.on("error", complain);
  map.on("move", () => {
    over.jumpTo({ center: map.getCenter(), zoom: map.getZoom() });
    draw();
    pen.clearRect(0, 0, width, height);
  });
  map.on("moveend", wind);
  reduced.addEventListener("change", wind);
  new ResizeObserver(size).observe(canvas);

  return {
    show(snapshot) { data = snapshot; selected = new Set(); frameData(); draw(); wind(); },
    setTime(value) { hours = value; draw(); wind(); },
    select(ids) { selected = ids; draw(); },
    theme(isDark) {
      colour = THEMES[isDark ? "dark" : "light"];
      repaint();
      pen.strokeStyle = colour.wind;
      pen.clearRect(0, 0, width, height);
      draw();
      wind();
    },
  };
}
