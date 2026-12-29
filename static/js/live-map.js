/* Administrators' live map: polls the rides in progress and moves their markers. */
(function () {
  "use strict";
  var REFRESH_MS = 5000;
  var el = document.getElementById("live-map"), data = document.getElementById("live-config");
  if (!el || !data) return;
  var config = JSON.parse(data.textContent);
  var list = document.getElementById("live-list"), count = document.getElementById("live-count");
  var empty = document.getElementById("live-empty"), error = document.getElementById("live-error");
  var simulate = document.getElementById("live-simulate");
  var map = null, markers = {}, timer = null, latest = 0;

  function text(tag, className, content) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = content;
    return node;
  }
  function minutes(total) {
    var h = Math.floor(total / 60), m = total % 60;
    return h ? h + " h " + (m ? m + " min" : "") : m + " min";
  }

  if (typeof L !== "undefined") {
    map = L.map(el, { scrollWheelZoom: false }).setView([36.82, 10.2], 12);
    // Same tile policy as stations-map.js: OpenStreetMap needs a Referer (origin only).
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);
    config.stations.forEach(function (s) {
      L.circleMarker([s.lat, s.lng], { radius: 6, weight: 2, color: "#fff", fillColor: "#0b8a5f", fillOpacity: 1 })
        .addTo(map).bindTooltip(text("span", "", s.name + " · " + s.docked + "/" + s.capacity + " docks used"));
    });
    if (config.stations.length > 1) {
      map.fitBounds(config.stations.map(function (s) { return [s.lat, s.lng]; }), { padding: [30, 30] });
    } else if (config.stations.length) {
      map.setView([config.stations[0].lat, config.stations[0].lng], 14);
    }
  }

  function eachMarker(action) {
    Object.keys(markers).forEach(function (id) { action(markers[id].getElement()); });
  }
  if (map) map.on("zoomstart viewprereset", function () {
    eachMarker(function (icon) { icon.classList.remove("is-moving"); });
  });

  function popup(ride) {
    var box = document.createElement("div");
    box.appendChild(text("strong", "d-block", ride.bike + (ride.battery === null ? "" : " · " + ride.battery + "%")));
    box.appendChild(text("span", "d-block", ride.rider));
    box.appendChild(text("span", "d-block", "From " + ride.station + ", " + minutes(ride.minutes)));
    if (ride.late) box.appendChild(text("span", "d-block text-danger", "Past the booked time"));
    return box;
  }

  function draw(rides) {
    var seen = {};
    rides.forEach(function (ride) {
      seen[ride.id] = true;
      if (!map) return;
      var marker = markers[ride.id];
      if (!marker) {
        marker = markers[ride.id] = L.marker([ride.lat, ride.lng], {
          title: ride.bike, alt: "Bike " + ride.bike,
          icon: L.divIcon({ className: "sb-rider", iconSize: [34, 34], html: '<i class="bi bi-bicycle"></i>' })
        }).addTo(map).bindPopup("");
      }
      marker.getElement().classList.add("is-moving");
      marker.setLatLng([ride.lat, ride.lng]);
      marker.setPopupContent(popup(ride));
      marker.getElement().classList.toggle("is-late", ride.late);
      marker.getElement().classList.toggle("is-simulated", ride.simulated);
    });
    Object.keys(markers).forEach(function (id) {
      if (!seen[id]) { markers[id].remove(); delete markers[id]; }
    });

    var focused = document.activeElement && document.activeElement.dataset.ride;
    list.textContent = "";
    rides.forEach(function (ride) {
      var row = document.createElement("button");
      row.type = "button";
      row.className = "sb-live-ride";
      row.dataset.ride = ride.id;
      var left = text("span", "min-w-0", "");
      left.appendChild(text("span", "d-block fw-semibold", ride.bike + " · " + ride.rider));
      left.appendChild(text("span", "d-block small text-muted", "From " + ride.station));
      row.appendChild(left);
      row.appendChild(text("span", "sb-status " + (ride.late ? "sb-status-late" : "sb-status-IN_USE"),
                           (ride.late ? "Late · " : "") + minutes(ride.minutes)));
      row.addEventListener("click", function () {
        var marker = markers[ride.id];
        if (!marker) return;
        map.setView(marker.getLatLng(), Math.max(map.getZoom(), 14));
        marker.openPopup();
      });
      list.appendChild(row);
      if (focused === String(ride.id)) row.focus({ preventScroll: true });
    });
    count.textContent = rides.length;
    empty.hidden = rides.length > 0;
  }

  function refresh() {
    clearTimeout(timer);
    if (document.hidden) { timer = setTimeout(refresh, REFRESH_MS); return; }
    var request = ++latest;  // changing the number of bikes makes an older answer useless
    fetch(config.url + "?simulate=" + simulate.value, { headers: { Accept: "application/json" } }).then(function (response) {
      if (!response.ok) throw new Error(response.status);
      return response.json();
    }).then(function (result) {
      if (request !== latest) return;
      error.textContent = "";
      draw(result.rides);
    }).catch(function () {
      error.textContent = "The positions can't be refreshed. Trying again…";
    }).finally(function () {
      if (request === latest) timer = setTimeout(refresh, REFRESH_MS);
    });
  }

  // The choice is remembered in this browser.
  try {
    var saved = localStorage.getItem("sb-simulated-bikes");
    if (saved !== null && simulate.querySelector('option[value="' + CSS.escape(saved) + '"]')) simulate.value = saved;
  } catch (e) { /* private mode */ }
  simulate.addEventListener("change", function () {
    try { localStorage.setItem("sb-simulated-bikes", simulate.value); } catch (e) { /* private mode */ }
    refresh();
  });
  refresh();
})();
