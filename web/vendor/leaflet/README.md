# Leaflet 1.9.4

Source: npm `leaflet@1.9.4`, stable upstream release.

Only `dist/leaflet.js`, `dist/leaflet.css` and the upstream BSD 2-Clause `LICENSE`
are included. The dashboard uses SVG circle markers and zoom controls, so marker
and layer-control image assets are not required. No external library CDN is used.

The HTML exporter embeds these files. JavaScript remains inert until the map tab
opens; OSM raster tiles are requested only for the current view over HTTP(S).
Do not add tile prefetching, an offline cache, or restrictive referrer policies.

- https://leafletjs.com/reference-1.9.4.html
- https://operations.osmfoundation.org/policies/tiles/
