/* Station map (Leaflet + OpenStreetMap). Reads its points from <script id="station-points" type="application/json">. */
(function () {
  "use strict";
  var el = document.getElementById("station-map");
  var data = document.getElementById("station-points");
  if (!el || !data || typeof L === "undefined") return;

  var points = JSON.parse(data.textContent);
  if (!points.length) return;

  var map = L.map(el, { scrollWheelZoom: false, zoomControl: true });
  // OpenStreetMap's tile usage policy: one tile host (no a/b/c subdomains) and a Referer header on every
  // request. The site's own Referrer-Policy is "same-origin", which would send no Referer to
  // tile.openstreetmap.org and get every tile answered with "403 Access blocked". So the tile requests
  // (only those) send the origin of this site, never the full page address.
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    referrerPolicy: "strict-origin-when-cross-origin",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
  }).addTo(map);

  var css = getComputedStyle(document.documentElement);
  function colour(available) {
    if (available === 0) return "#dc3545";
    if (available < 3) return css.getPropertyValue("--sb-accent").trim() || "#f4a51c";
    return css.getPropertyValue("--sb-brand").trim() || "#0b8a5f";
  }
  function escapeHtml(text) {
    var div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
  }

  var bounds = [];
  points.forEach(function (p) {
    var marker = L.circleMarker([p.lat, p.lng], {
      radius: 11, weight: 3, color: "#ffffff", fillColor: colour(p.available), fillOpacity: 1
    }).addTo(map);
    var html = "<strong>" + escapeHtml(p.name) + "</strong><br>" + p.available + " bike" + (p.available === 1 ? "" : "s") + " available now";
    if (p.classic !== null) html += '<br><span style="opacity:.75">' + p.classic + " classic · " + p.electric + " electric</span>";
    if (p.url) html += '<br><a href="' + p.url + '">View station →</a>';
    marker.bindPopup(html);
    marker.bindTooltip(p.name + " · " + p.available, { direction: "top", offset: [0, -8] });
    bounds.push([p.lat, p.lng]);
  });

  if (bounds.length === 1) map.setView(bounds[0], 15);
  else map.fitBounds(bounds, { padding: [30, 30] });

  // Highlight a station on the map when its card is hovered or focused.
  document.querySelectorAll("[data-station-lat]").forEach(function (card) {
    function focus() { map.panTo([parseFloat(card.dataset.stationLat), parseFloat(card.dataset.stationLng)]); }
    card.addEventListener("mouseenter", focus);
    card.addEventListener("focus", focus);
  });

  // Client-side filter of the station list.
  var filter = document.getElementById("station-filter");
  if (filter) {
    var empty = document.getElementById("station-filter-empty");
    filter.addEventListener("input", function () {
      var q = filter.value.trim().toLowerCase(), shown = 0;
      document.querySelectorAll("[data-station-name]").forEach(function (card) {
        var match = card.dataset.stationName.indexOf(q) !== -1;
        card.hidden = !match;
        if (match) shown++;
      });
      if (empty) empty.hidden = shown !== 0;
    });
  }
})();
