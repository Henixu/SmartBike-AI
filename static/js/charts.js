/* Hover and keyboard tooltip for the server-rendered SVG charts (intelligence/charts.py).
   The charts are complete without this script: it only adds a readout of the values at the hovered or focused
   position, plus a crosshair on line charts. Everything is inserted with textContent. */
(function () {
  "use strict";

  document.querySelectorAll("figure.viz").forEach(function (figure) {
    var svg = figure.querySelector("svg");
    var hits = figure.querySelectorAll(".viz-hit");
    if (!svg || !hits.length) return;

    var crosshair = figure.querySelector(".viz-crosshair");
    var tip = document.createElement("div");
    tip.className = "viz-tip";
    tip.hidden = true;
    figure.appendChild(tip);

    function render(data) {
      tip.textContent = "";
      var label = document.createElement("div");
      label.className = "viz-tip-label";
      label.textContent = data.label;
      tip.appendChild(label);
      data.rows.forEach(function (row) {
        var line = document.createElement("div");
        line.className = "viz-tip-row";
        var key = document.createElement("span");
        key.className = "viz-key viz-s" + row.slot;
        var value = document.createElement("strong");
        value.textContent = row.value;
        var name = document.createElement("span");
        name.className = "viz-tip-name";
        name.textContent = row.name;
        line.append(key, value, name);
        tip.appendChild(line);
      });
    }

    function show(hit, clientX) {
      var data;
      try { data = JSON.parse(hit.dataset.tip); } catch (e) { return; }
      render(data);
      tip.hidden = false;

      // Position from the hit's on-screen box, so it works at any chart size and after the chart scrolls.
      var box = figure.getBoundingClientRect();
      var rect = hit.getBoundingClientRect();
      var x = (clientX !== undefined ? clientX : rect.left + rect.width / 2) - box.left;
      var y = rect.top - box.top;
      var half = tip.offsetWidth / 2;
      x = Math.max(half, Math.min(box.width - half, x));
      tip.style.left = x + "px";
      tip.style.top = Math.max(0, y) + "px";

      if (crosshair) {
        var cx = hit.dataset.cx;
        crosshair.setAttribute("x1", cx);
        crosshair.setAttribute("x2", cx);
        crosshair.removeAttribute("hidden");
      }
    }

    function hide() {
      tip.hidden = true;
      if (crosshair) crosshair.setAttribute("hidden", "");
    }

    hits.forEach(function (hit) {
      hit.addEventListener("pointerenter", function (e) { show(hit, e.clientX); });
      hit.addEventListener("pointermove", function (e) { show(hit, e.clientX); });
      hit.addEventListener("pointerleave", hide);
      hit.addEventListener("focus", function () { show(hit); });
      hit.addEventListener("blur", hide);
    });
    figure.addEventListener("keydown", function (e) { if (e.key === "Escape") hide(); });
  });
})();
