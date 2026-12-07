/* Copying-pattern map: a small force-directed graph drawn as SVG (no external libraries). */
(function () {
  var NS = "http://www.w3.org/2000/svg";
  var PALETTE = ["#3b6fe0", "#8b6fe0", "#22b5a5", "#e0a030", "#d9559a", "#7fb832"];
  var RED = "#e5534b";

  function el(name, attrs, parent) {
    var n = document.createElementNS(NS, name);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  function layout(nodes, edges, W, H) {
    var n = nodes.length, idx = {};
    nodes.forEach(function (d, i) {
      var a = (2 * Math.PI * i) / Math.max(n, 1);
      d.x = W / 2 + Math.cos(a) * W * 0.3;
      d.y = H / 2 + Math.sin(a) * H * 0.3;
      idx[d.id] = d;
    });
    var links = edges.map(function (e) { return { s: idx[e.a], t: idx[e.b], w: e.score }; })
      .filter(function (l) { return l.s && l.t; });
    var focus = nodes.filter(function (d) { return d.focus; });
    var pin = focus.length === 1 ? focus[0] : null;
    if (pin) { pin.x = W / 2; pin.y = H / 2; }
    var k = Math.sqrt((W * H) / Math.max(n, 1)) * 0.7, iters = 350;
    for (var it = 0; it < iters; it++) {
      var temp = (1 - it / iters) * 12 + 0.4;
      nodes.forEach(function (d) { d.dx = 0; d.dy = 0; });
      for (var i = 0; i < n; i++) for (var j = i + 1; j < n; j++) {
        var a = nodes[i], b = nodes[j], dx = a.x - b.x, dy = a.y - b.y;
        var dist = Math.sqrt(dx * dx + dy * dy) || 0.01, f = (k * k) / dist;
        dx = (dx / dist) * f; dy = (dy / dist) * f;
        a.dx += dx; a.dy += dy; b.dx -= dx; b.dy -= dy;
      }
      links.forEach(function (l) {
        var dx = l.s.x - l.t.x, dy = l.s.y - l.t.y;
        var dist = Math.sqrt(dx * dx + dy * dy) || 0.01;
        var f = ((dist * dist) / k) * (0.25 + l.w / 120);
        dx = (dx / dist) * f; dy = (dy / dist) * f;
        l.s.dx -= dx; l.s.dy -= dy; l.t.dx += dx; l.t.dy += dy;
      });
      nodes.forEach(function (d) {
        d.dx += (W / 2 - d.x) * 0.02; d.dy += (H / 2 - d.y) * 0.02;
        if (d === pin) return;
        var m = Math.sqrt(d.dx * d.dx + d.dy * d.dy) || 0.01, s = Math.min(m, temp);
        d.x += (d.dx / m) * s; d.y += (d.dy / m) * s;
      });
    }
    return links;
  }

  function fit(nodes, W, H) {
    var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    nodes.forEach(function (d) {
      minX = Math.min(minX, d.x); maxX = Math.max(maxX, d.x);
      minY = Math.min(minY, d.y); maxY = Math.max(maxY, d.y);
    });
    var mx = 80, myTop = 34, myBot = 56;
    var sx = maxX > minX ? (W - 2 * mx) / (maxX - minX) : 0;
    var sy = maxY > minY ? (H - myTop - myBot) / (maxY - minY) : 0;
    nodes.forEach(function (d) {
      d.x = sx ? mx + (d.x - minX) * sx : W / 2;
      d.y = sy ? myTop + (d.y - minY) * sy : myTop + (H - myTop - myBot) / 2;
    });
  }

  function color(score) {
    return score >= 75 ? RED : score >= 50 ? "#e8803a" : score >= 25 ? "#e0a030" : "#6b7a99";
  }

  function initials(name) {
    var p = (name || "?").replace(/\./g, " ").split(/\s+/).filter(Boolean);
    return ((p[0] || "?")[0] + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase();
  }

  function draw(host) {
    var src = document.getElementById(host.id + "-data");
    if (!src) return;
    var data = JSON.parse(src.textContent), nodes = data.nodes, edges = data.edges;
    if (!nodes.length) return;
    var W = 760, H = Math.max(240, parseInt(host.getAttribute("data-height"), 10) || 320);
    var links = layout(nodes, edges, W, H);
    fit(nodes, W, H);

    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "Graph of students with matching submissions" }, host);

    links.forEach(function (l, i) {
      var e = edges.filter(function (x) { return x.a === l.s.id && x.b === l.t.id; })[0] || {};
      var wrap = e.url ? el("a", { href: e.url }, svg) : el("g", {}, svg);
      var ln = el("line", { x1: l.s.x, y1: l.s.y, x2: l.t.x, y2: l.t.y, stroke: color(l.w),
        "stroke-width": 1 + l.w / 28, "stroke-opacity": 0.75, "stroke-linecap": "round" }, wrap);
      el("title", {}, ln).textContent = l.s.name + " and " + l.t.name + ": " + Math.round(l.w) + "% match";
      var t = el("text", { x: (l.s.x + l.t.x) / 2, y: (l.s.y + l.t.y) / 2 + 3, "text-anchor": "middle", "class": "elabel" }, wrap);
      t.textContent = Math.round(l.w) + "%";
    });

    nodes.forEach(function (d) {
      var wrap = d.url ? el("a", { href: d.url }, svg) : el("g", {}, svg);
      var r = d.focus ? 21 : 17;
      var fill = d.focus ? RED : PALETTE[(d.group || 0) % PALETTE.length];
      var c = el("circle", { cx: d.x, cy: d.y, r: r, fill: fill, stroke: "#0f141d", "stroke-width": 2 }, wrap);
      el("title", {}, c).textContent = d.tip;
      el("text", { x: d.x, y: d.y + 4, "text-anchor": "middle", "class": "ini" }, wrap).textContent = initials(d.name);
      var nm = d.name.length > 18 ? d.name.slice(0, 17) + "…" : d.name;
      el("text", { x: d.x, y: d.y + r + 13, "text-anchor": "middle", "class": "nlabel" }, wrap).textContent = nm;
      el("text", { x: d.x, y: d.y + r + 25, "text-anchor": "middle", "class": "nsub" }, wrap).textContent = d.sub;
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll(".graph").forEach(draw);
  });
})();
