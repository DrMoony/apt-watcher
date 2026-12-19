// Offline integration check: map filters, lazy loading, detail navigation and teardown.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
let viewportWidth = 648;
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.events = {}; this.clientWidth = viewportWidth; }
  setAttribute(k, v) { this.attrs[k] = v; }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(k, f) { this.events[k] = f; }
  remove() { this.removed = true; }
}
const document = {getElementById: () => null, createElement: (t) => new Element(t),
  createTextNode: (t) => t, createElementNS: (_ns, t) => new Element(t)};
const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const script = html.split("<script>")[1].split("</script>")[0];
const context = vm.createContext({document, location: {protocol: "https:"}, __opened: []});
const api = vm.runInContext(script.slice(0, script.indexOf("(function theme()")) +
  "\nopenDetail = (id) => __opened.push(id); ({state, mapItems, mapDotStyle, renderMap, closeMap, visibleComplexes, tileValue})", context);
const trades = (n, price) => Array.from({length: n}, () => ({date: "2026-12-01", price, area: 84}))
  .concat(Array.from({length: 4}, () => ({date: "2026-08-01", price: 100000, area: 84})));
const w84 = {id: "a84", label: "단지A 84", type: "84", trades: trades(4, 110000), asks: []};
const w59 = {id: "a59", label: "단지A 59", type: "59", trades: trades(8, 110000), asks: []};
api.state.data = {today: "2026-12-19", complexes: [
  {id: "a", label: "단지A", region: "동쪽", favorite: true, places: {lat: 37.5, lon: 127.1}, watches: [w84, w59]},
  {id: "b", label: "단지B", region: "서쪽", places: {lat: 37.55, lon: 127}, watches: [{...w84, id: "b84", trades: []}]},
  {id: "missing", region: "동쪽", watches: [w84]}
]};
let items = api.mapItems(api.visibleComplexes());
assert.equal(items.length, 2); // missing coordinates never become (0, 0)
assert.equal(items[0].w.id, "a84");
assert.equal(items[0].value, api.tileValue(items[0])); // same data rules as market tiles
assert.equal(items[1].value, null);
api.state.type = "all";
items = api.mapItems(api.visibleComplexes());
assert.equal(items.length, 2);
assert.equal(items[0].w.id, "a59"); // one dot per complex, even with multiple sizes
api.state.favOnly = true;
assert.equal(api.mapItems(api.visibleComplexes()).length, 1);
api.state.favOnly = false;
api.state.region = "서쪽";
assert.equal(api.mapItems(api.visibleComplexes())[0].c.id, "b");
api.state.region = "전체"; api.state.type = "84";
assert.ok(api.mapDotStyle(items[0], 8).fillColor.includes("var(--tile-up)"));
assert.equal(api.mapDotStyle(items[1], 8).fillColor, "var(--tile-mid)");
assert.ok(api.mapDotStyle(items[0], 8).radius > api.mapDotStyle(items[1], 8).radius);
let creations = 0, removals = 0, fitted = 0, restored = 0;
const markers = [], tiles = [];
context.L = {
  map: () => { creations++; return {getCenter: () => ({lat: 37.5, lng: 127.1}), getZoom: () => 12,
    fitBounds: () => {fitted++;}, setView: () => {restored++;}, remove: () => {removals++;}, attributionControl: {addAttribution: () => {}}}; },
  control: {zoom: () => ({addTo: () => {}})},
  tileLayer: (url, options) => { const t = {url, options, events: {}, on(k, f) {this.events[k] = f; return this;}, addTo() {return this;}}; tiles.push(t); return t; },
  circleMarker: (coords, style) => {
    const marker = {coords, style, element: new Element("path"), events: {},
      addTo() {return this;}, bindTooltip() {return this;}, on(k, f) {this.events[k] = f;}, getElement() {return this.element;}};
    markers.push(marker); return marker;
  }
};
assert.equal(creations, 0); assert.equal(tiles.length, 0); // no tile fetch before map view
api.renderMap(new Element("root"));
assert.equal(creations, 1); assert.equal(markers.length, 2);
assert.equal(tiles[0].url, "https://tile.openstreetmap.org/{z}/{x}/{y}.png");
assert.match(tiles[0].options.attribution, /OpenStreetMap/);
assert.equal(tiles[0].options.keepBuffer, 0);
markers[0].events.click();
assert.equal(context.__opened.at(-1), "a84");
let prevented = false;
markers[1].element.events.keydown({key: "Enter", preventDefault: () => {prevented = true;}});
assert.ok(prevented); assert.equal(context.__opened.at(-1), "b84");
assert.equal(markers[0].element.attrs.role, "button");
api.closeMap(); assert.equal(removals, 1);
api.closeMap(); assert.equal(removals, 1);
api.renderMap(new Element("root"));
assert.equal(restored, 1); // returning from detail retains the same view
api.closeMap();
viewportWidth = 361;
api.renderMap(new Element("root"));
assert.equal(fitted, 2); // desktop-to-phone reflow fits the visible complexes again
api.closeMap();
const tilesBeforeFile = tiles.length;
context.location.protocol = "file:";
api.renderMap(new Element("root"));
assert.equal(tiles.length, tilesBeforeFile); // file:// must not make unidentifiable OSM tile requests
api.closeMap();
delete context.L;
const fallback = new Element("root");
api.renderMap(fallback);
const listing = fallback.children.find((n) => n.tag === "details");
assert.equal(listing.open, true); // detail buttons remain available when library fails
assert.ok(fallback.children.some((n) => /단지 목록/.test(n.textContent || "")));
console.log("map tests ok");
