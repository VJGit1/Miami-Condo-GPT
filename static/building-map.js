const panel = document.getElementById("building-map");
const homeMap = panel.hasAttribute("data-home-map");
const launch = panel.querySelector("[data-load-city]");
const cityStops = [...panel.querySelectorAll("[data-city-stop]")];
const container = document.getElementById("building-map-canvas");
const status = document.getElementById("building-map-status");
const points = JSON.parse(document.getElementById("building-map-data").textContent);
const locations = new Map(points.map(point => [String(point.id), point]));
const rows = [...document.querySelectorAll("tr[data-map-id]")].filter(row => locations.has(row.dataset.mapId));
const listButtons = [...panel.querySelectorAll("[data-map-list-id]")];
const mode = panel.querySelector("[data-map-mode]");
const reset = panel.querySelector("[data-map-reset]");
const scrollToRow = panel.querySelector("[data-map-scroll]");
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const version = "6.23.0";
const cityViews = {
  south: { center: [-80.1338, 25.778], zoom: 14.9 },
  mid: { center: [-80.1228, 25.8155], zoom: 15.2 },
  north: { center: [-80.1196, 25.8528], zoom: 15.1 },
};
let cityStop = "south";
const pins = new Map();
let map, popup, bounds;
let activeId = null;
let loading = false;
let ready = false;
let tilted = true;

function loadStyles() {
  return new Promise((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "https://unpkg.com/maplibre-gl@" + version + "/dist/maplibre-gl.css";
    link.onload = resolve;
    link.onerror = () => {
      link.remove();
      reject(new Error("Map stylesheet unavailable"));
    };
    document.head.append(link);
  });
}

function camera() {
  return { pitch: tilted ? 55 : 0, bearing: tilted ? -18 : 0, duration: reducedMotion.matches ? 0 : 550 };
}

function styleAtlas() {
  const colors = {
    background: ["background-color", "#edf1e9"],
    water: ["fill-color", "#94b8c6"],
    landcover_sand: ["fill-color", "#e4d6b7"],
    landuse_residential: ["fill-color", "#e1e7de"],
    park: ["fill-color", "#c5d4be"],
    building: ["fill-color", "#9eaeac"],
    "building-3d": ["fill-extrusion-color", "#8faaa8"],
  };
  for (const layer of map.getStyle().layers) {
    const paint = colors[layer.id];
    if (paint) map.setPaintProperty(layer.id, ...paint);
    if (layer.type === "line" && layer.id.startsWith("road_") && !layer.id.includes("rail")) {
      map.setPaintProperty(layer.id, "line-color", layer.id.endsWith("casing") ? "#c3cfcb" : "#f7f5ea");
    }
    if (layer.type === "symbol" && /^(poi_|highway-(name-(minor|path)|shield)|road_(shield|one_way))/.test(layer.id)) {
      map.setLayoutProperty(layer.id, "visibility", "none");
    }
  }
}

function coordinates(point) {
  return [point.longitude, point.latitude];
}

function popupContent(point) {
  const content = document.createElement("div");
  const name = document.createElement("strong");
  name.textContent = point.name;
  content.append(name);
  const address = document.createElement("p");
  address.textContent = point.address;
  content.append(address);
  if (point.sales !== null) {
    const sales = document.createElement("p");
    sales.textContent = new Intl.NumberFormat().format(point.sales) + (point.sales === 1 ? " sale" : " sales");
    content.append(sales);
  }
  return content;
}

function updateSelection() {
  for (const row of rows) {
    const selected = row.dataset.mapId === activeId;
    row.classList.toggle("map-row-selected", selected);
    row.querySelector(".table-map-button").setAttribute("aria-pressed", String(selected));
  }
  for (const button of listButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.mapListId === activeId));
  }
  for (const [id, pin] of pins) {
    pin.setAttribute("aria-pressed", String(id === activeId));
  }
  if (scrollToRow) scrollToRow.hidden = !rows.some(row => row.dataset.mapId === activeId);

  if (!ready) return;
  if (activeId === null) {
    popup.remove();
    if (points.length) map.fitBounds(bounds, { padding: 48, maxZoom: 16.1, ...camera() });
    else map.easeTo({ ...cityViews[cityStop], ...camera() });
    status.textContent = points.length ? "Select a pin or a building in the answer." : "Pan, tilt, or zoom to explore the coastline.";
    return;
  }
  const point = locations.get(activeId);
  map.easeTo({ center: coordinates(point), zoom: 16.5, ...camera() });
  popup.setLngLat(coordinates(point)).setDOMContent(popupContent(point)).addTo(map);
  status.textContent = "Selected " + point.name + ".";
}

function selectBuilding(id) {
  activeId = id;
  panel.open = true;
  updateSelection();
}

async function openMap() {
  if (map) {
    map.resize();
    return;
  }
  if (loading) return;
  loading = true;
  status.hidden = false;
  status.textContent = "Loading the Miami map…";
  if (launch) launch.disabled = true;
  container.hidden = false;
  try {
    const [lib] = await Promise.all([
      import("https://unpkg.com/maplibre-gl@" + version + "/dist/maplibre-gl.mjs"),
      loadStyles(),
    ]);
    bounds = new lib.LngLatBounds();
    for (const point of points) bounds.extend(coordinates(point));
    map = new lib.Map({
      container,
      style: "https://tiles.openfreemap.org/styles/liberty",
      ...cityViews[cityStop],
      ...camera(),
      maxPitch: 70,
      renderWorldCopies: false,
      scrollZoom: false,
      cooperativeGestures: homeMap,
    });
    if (homeMap) map.once("style.load", styleAtlas);
    map.addControl(new lib.NavigationControl({ visualizePitch: true }), "top-right");
    popup = new lib.Popup({ offset: 20, closeOnClick: false, focusAfterOpen: false });

    for (const [index, point] of points.entries()) {
      const id = String(point.id);
      const pin = document.createElement("button");
      pin.type = "button";
      pin.className = "building-pin";
      pin.textContent = String(index + 1);
      pin.setAttribute("aria-label", point.name);
      pin.addEventListener("click", () => selectBuilding(id));
      pins.set(id, pin);
      new lib.Marker({ element: pin, anchor: "center" }).setLngLat(coordinates(point)).addTo(map);
    }
    map.once("load", () => {
      ready = true;
      if (homeMap) {
        panel.classList.add("city-map-ready");
        launch.hidden = true;
        status.hidden = true;
        for (const button of cityStops) button.disabled = false;
      }
      mode.disabled = false;
      reset.disabled = false;
      for (const button of listButtons) button.disabled = false;
      updateSelection();
    });
    map.on("error", () => {
      status.hidden = false;
      status.textContent = "Some map data could not load. The answer and building list are still available.";
    });
  } catch {
    if (map) map.remove();
    map = undefined;
    ready = false;
    pins.clear();
    container.hidden = true;
    if (launch) launch.disabled = false;
    status.textContent = homeMap ? "The live map could not load." : "The 3D map could not load. The answer and building list are still available.";
  } finally {
    loading = false;
  }
}

for (const row of rows) {
  const id = row.dataset.mapId;
  const button = row.querySelector(".table-map-button");
  button.setAttribute("aria-label", "Show " + locations.get(id).name + " on the map");
  button.setAttribute("aria-pressed", "false");
  if (button.textContent.trim()) {
    row.querySelector("[data-map-label]").hidden = true;
  } else {
    button.textContent = locations.get(id).name;
  }
  button.hidden = false;
  row.addEventListener("click", () => selectBuilding(id));
}
for (const button of listButtons) {
  button.addEventListener("click", () => selectBuilding(button.dataset.mapListId));
}
mode.addEventListener("click", () => {
  tilted = !tilted;
  mode.setAttribute("aria-pressed", String(tilted));
  map.easeTo(camera());
});
function setCityStop(stop) {
  cityStop = stop;
  for (const button of cityStops) {
    button.setAttribute("aria-pressed", String(button.dataset.cityStop === stop));
  }
  updateSelection();
}

reset.addEventListener("click", () => {
  activeId = null;
  if (homeMap) setCityStop("south");
  else updateSelection();
});
scrollToRow?.addEventListener("click", () => {
  rows.find(row => row.dataset.mapId === activeId)?.querySelector(".table-map-button").focus();
});

if (homeMap) {
  for (const button of cityStops) {
    button.addEventListener("click", () => setCityStop(button.dataset.cityStop));
  }
  launch.hidden = false;
  launch.addEventListener("click", openMap);
  const touchFirst = window.matchMedia("(pointer: coarse)").matches;
  if (!touchFirst && !reducedMotion.matches && !navigator.connection?.saveData) {
    requestAnimationFrame(() => requestAnimationFrame(openMap));
  }
} else {
  panel.addEventListener("toggle", () => {
    if (panel.open) openMap();
  });
  if (panel.open) openMap();
}
