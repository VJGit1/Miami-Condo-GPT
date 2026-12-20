const panel = document.getElementById("building-map");
const container = document.getElementById("building-map-canvas");
const status = document.getElementById("building-map-status");
const points = JSON.parse(document.getElementById("building-map-data").textContent);
const listButtons = [...panel.querySelectorAll("[data-map-index]")];
const mode = panel.querySelector("[data-map-mode]");
const reset = panel.querySelector("[data-map-reset]");
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const version = "6.23.0";
let map;
let loading = false;
let tilted = true;

function loadStyles() {
  return new Promise((resolve, reject) => {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "https://unpkg.com/maplibre-gl@" + version + "/dist/maplibre-gl.css";
    link.onload = resolve;
    link.onerror = reject;
    document.head.append(link);
  });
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

async function openMap() {
  if (map) {
    map.resize();
    return;
  }
  if (loading) return;
  loading = true;
  status.textContent = "Loading the Miami map\u2026";
  container.hidden = false;

  try {
    const [lib] = await Promise.all([
      import("https://unpkg.com/maplibre-gl@" + version + "/dist/maplibre-gl.mjs"),
      loadStyles(),
    ]);
    const bounds = new lib.LngLatBounds();
    for (const point of points) bounds.extend([point.longitude, point.latitude]);

    const camera = () => ({ pitch: tilted ? 55 : 0, bearing: 0, duration: reduceMotion.matches ? 0 : 500 });
    const showAll = () => map.fitBounds(bounds, { padding: 52, maxZoom: 16.5, ...camera() });
    map = new lib.Map({
      container,
      style: "https://tiles.openfreemap.org/styles/liberty",
      center: bounds.getCenter(),
      zoom: 13,
      pitch: 55,
      maxPitch: 70,
      renderWorldCopies: false,
      scrollZoom: false,
    });
    map.addControl(new lib.NavigationControl({ visualizePitch: true }), "top-right");
    map.once("load", () => {
      status.textContent = "Select a building to zoom in. Building heights depend on map coverage.";
      mode.disabled = false;
      reset.disabled = false;
      for (const button of listButtons) button.disabled = false;
      showAll();
    });
    map.on("error", () => {
      status.textContent = "Some map data could not load. The building list and answer are still available.";
    });

    const markers = points.map((point, index) => {
      const pin = document.createElement("button");
      pin.type = "button";
      pin.className = "building-pin";
      pin.textContent = String(index + 1);
      pin.setAttribute("aria-label", point.name);
      return new lib.Marker({ element: pin, anchor: "center" })
        .setLngLat([point.longitude, point.latitude])
        .setPopup(new lib.Popup({ offset: 23 }).setDOMContent(popupContent(point)))
        .addTo(map);
    });

    for (const button of listButtons) {
      button.addEventListener("click", () => {
        const index = Number(button.dataset.mapIndex);
        const point = points[index];
        map.easeTo({ center: [point.longitude, point.latitude], zoom: 16.5, ...camera() });
        if (!markers[index].getPopup().isOpen()) markers[index].togglePopup();
      });
    }
    mode.addEventListener("click", () => {
      tilted = !tilted;
      mode.setAttribute("aria-pressed", String(tilted));
      map.easeTo(camera());
    });
    reset.addEventListener("click", showAll);
  } catch {
    if (map) map.remove();
    map = undefined;
    container.hidden = true;
    status.textContent = "The interactive map is unavailable in this browser. You can still use the building list.";
  } finally {
    loading = false;
  }
}

panel.addEventListener("toggle", () => {
  if (panel.open) openMap();
});
if (panel.open) openMap();
