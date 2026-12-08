/* Solar system model for the Solar page. A canvas, no dependencies. Distances are
   compressed so the outer worlds stay in frame; orbital periods keep their real ratios.
   Nothing here writes a style attribute: the Content-Security-Policy forbids inline style. */
(function () {
  var canvas = document.getElementById("solar-canvas");
  var pauseBtn = document.getElementById("solar-pause");
  var rate = document.getElementById("solar-rate");
  var rateVal = document.getElementById("solar-rate-val");
  var allBtn = document.getElementById("solar-all");
  var nameEl = document.getElementById("solar-name");
  var kindEl = document.getElementById("solar-kind");
  var blurbEl = document.getElementById("solar-blurb");
  var factsEl = document.getElementById("solar-facts");
  var whenEl = document.getElementById("solar-when");
  var live = document.getElementById("solar-live");
  if (!canvas || !canvas.getContext) return;
  var ctx = canvas.getContext("2d");
  if (!ctx) return;

  var YEAR = 16;
  var bodies = [
    { id: "sun", name: "Sun", kind: "Star", color: "#ffd7a1", radius: 2.35, orbit: 0, days: 0, e: 0, inc: 0, phase: 0, tilt: 0,
      blurb: "The mass that holds the rest of this model in orbit. Distances are compressed so the outer worlds stay visible; the periods keep their real ratios.",
      facts: [["Type", "G-type star"], ["Diameter", "1.39 million km"], ["Planets", "8, plus dwarf planets"]] },
    { id: "mercury", name: "Mercury", kind: "Planet", color: "#b7ada4", radius: 0.32, au: 0.387, days: 88, e: 0.206, inc: 7, phase: 0.4,
      blurb: "The smallest planet and the one with the most stretched orbit. It has no moons and almost no air.",
      facts: [["Diameter", "4,879 km"], ["Mean distance", "0.39 AU"], ["Year", "88 Earth days"], ["Moons", "None"]] },
    { id: "venus", name: "Venus", kind: "Planet", color: "#e6d2a8", radius: 0.52, au: 0.723, days: 224.7, e: 0.007, inc: 3.4, phase: 1.7,
      blurb: "Wrapped in a thick carbon-dioxide atmosphere. Its surface is the hottest of the eight planets, and it spins backwards.",
      facts: [["Diameter", "12,104 km"], ["Mean distance", "0.72 AU"], ["Year", "224.7 Earth days"], ["Moons", "None"]] },
    { id: "earth", name: "Earth", kind: "Planet", color: "#3d7ec4", radius: 0.54, au: 1, days: 365.2, e: 0.017, inc: 0, phase: 2.4, moon: true,
      blurb: "The only world known to keep liquid water on its surface. One moon travels with it.",
      facts: [["Diameter", "12,756 km"], ["Mean distance", "1 AU"], ["Year", "365.2 Earth days"], ["Moons", "1"]] },
    { id: "mars", name: "Mars", kind: "Planet", color: "#c2653a", radius: 0.4, au: 1.524, days: 687, e: 0.093, inc: 1.85, phase: 4.1,
      blurb: "Iron oxide dust gives it the rust colour. Two small moons, Phobos and Deimos, orbit it.",
      facts: [["Diameter", "6,792 km"], ["Mean distance", "1.52 AU"], ["Year", "687 Earth days"], ["Moons", "2"]] },
    { id: "jupiter", name: "Jupiter", kind: "Planet", color: "#d7b48a", radius: 1.42, au: 5.204, days: 4331, e: 0.049, inc: 1.3, phase: 0.9,
      blurb: "The largest planet, a ball of gas with cloud bands and a long-lived storm. The IAU recognizes 115 moons.",
      facts: [["Diameter", "142,984 km"], ["Mean distance", "5.20 AU"], ["Year", "11.86 Earth years"], ["Moons", "115 known"]] },
    { id: "saturn", name: "Saturn", kind: "Planet", color: "#e6d3a1", radius: 1.18, au: 9.58, days: 10747, e: 0.056, inc: 2.49, phase: 3.3, rings: true, tilt: 26.7,
      blurb: "A gas giant whose rings are ice and rock. NASA counted 293 confirmed moons as of August 2026.",
      facts: [["Diameter", "120,536 km"], ["Mean distance", "9.57 AU"], ["Year", "29.45 Earth years"], ["Moons", "293 known"]] },
    { id: "uranus", name: "Uranus", kind: "Planet", color: "#9fd6d2", radius: 0.86, au: 19.19, days: 30589, e: 0.046, inc: 0.77, phase: 5.2, rings: true, tilt: 97.8,
      blurb: "An ice giant tipped on its side, so its seasons last decades. The NASA fact sheet lists 28 known moons.",
      facts: [["Diameter", "51,118 km"], ["Mean distance", "19.2 AU"], ["Year", "83.7 Earth years"], ["Moons", "28 known"]] },
    { id: "neptune", name: "Neptune", kind: "Planet", color: "#3c6fbe", radius: 0.84, au: 30.07, days: 59800, e: 0.011, inc: 1.77, phase: 1.2,
      blurb: "The outermost planet, deep blue from methane in its atmosphere. The NASA fact sheet lists 16 known moons.",
      facts: [["Diameter", "49,528 km"], ["Mean distance", "30.1 AU"], ["Year", "164 Earth years"], ["Moons", "16 known"]] },
    { id: "pluto", name: "Pluto", kind: "Dwarf planet", color: "#c4b4a4", radius: 0.24, au: 39.48, days: 90560, e: 0.249, inc: 17.2, phase: 2.8,
      blurb: "A dwarf planet on a steep, stretched orbit past Neptune. It has five moons; Charon is the large one.",
      facts: [["Diameter", "2,376 km"], ["Mean distance", "39.5 AU"], ["Year", "248 Earth years"], ["Moons", "5"]] }
  ];

  function span(au) { return 4.4 + Math.pow(au, 0.42) * 7.4; }
  for (var i = 0; i < bodies.length; i++) {
    var b = bodies[i];
    b.orbit = b.au ? span(b.au) : 0;
    b.inc = (b.inc || 0) * Math.PI / 180;
    b.tilt = (b.tilt || 0) * Math.PI / 180;
    b.trail = [];
  }

  var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var time = 0;
  var speed = 1;
  var paused = !!reduce;
  var focus = null;
  var steer = false;
  var raf = 0;
  var running = false;
  var last = 0;
  var dragging = false;
  var dragX = 0;
  var dragY = 0;
  var moved = false;
  var cam = { yaw: 0.62, pitch: 0.52, dist: 52, lookx: 0, looky: 0, lookz: 0 };
  var stars = [];
  var seed = 1;
  function rnd() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
  for (var s = 0; s < 220; s++) stars.push({ x: rnd(), y: rnd(), r: rnd() * 1.1 + 0.3, a: 0.25 + rnd() * 0.6 });

  function byId(id) {
    for (var n = 0; n < bodies.length; n++) if (bodies[n].id === id) return bodies[n];
    return null;
  }

  function world(body, t) {
    if (!body.orbit) return { x: 0, y: 0, z: 0 };
    var years = body.days / 365.2;
    var angle = (t / (years * YEAR)) * Math.PI * 2 + body.phase;
    var r = (body.orbit * (1 - body.e * body.e)) / (1 + body.e * Math.cos(angle));
    var x = Math.cos(angle) * r;
    var z0 = Math.sin(angle) * r;
    return { x: x, y: Math.sin(body.inc) * z0, z: Math.cos(body.inc) * z0 };
  }

  function eye() {
    var cp = Math.cos(cam.pitch);
    var sp = Math.sin(cam.pitch);
    return {
      x: cam.lookx + cam.dist * cp * Math.sin(cam.yaw),
      y: cam.looky + cam.dist * sp,
      z: cam.lookz + cam.dist * cp * Math.cos(cam.yaw)
    };
  }

  function basis(e) {
    var fx = cam.lookx - e.x;
    var fy = cam.looky - e.y;
    var fz = cam.lookz - e.z;
    var fl = Math.hypot(fx, fy, fz) || 1;
    fx /= fl; fy /= fl; fz /= fl;
    var ux = 0; var uy = 1; var uz = 0;
    var rx = uy * fz - uz * fy;
    var ry = uz * fx - ux * fz;
    var rz = ux * fy - uy * fx;
    var rl = Math.hypot(rx, ry, rz) || 1;
    rx /= rl; ry /= rl; rz /= rl;
    ux = ry * fz - rz * fy;
    uy = rz * fx - rx * fz;
    uz = rx * fy - ry * fx;
    return { fx: fx, fy: fy, fz: fz, rx: rx, ry: ry, rz: rz, ux: ux, uy: uy, uz: uz };
  }

  function project(p, e, b, w, h) {
    var dx = p.x - e.x; var dy = p.y - e.y; var dz = p.z - e.z;
    var cx = dx * b.rx + dy * b.ry + dz * b.rz;
    var cy = dx * b.ux + dy * b.uy + dz * b.uz;
    var cz = dx * b.fx + dy * b.fy + dz * b.fz;
    if (cz < 0.35) return null;
    var f = (h * 0.5) / Math.tan(0.36);
    return { x: w * 0.5 + (cx / cz) * f, y: h * 0.5 - (cy / cz) * f, s: f / cz, z: cz };
  }

  function mix(hex, t) {
    var n = parseInt(hex.slice(1), 16);
    var r = (n >> 16) & 255; var g = (n >> 8) & 255; var b = n & 255;
    r = Math.round(r + (255 - r) * t);
    g = Math.round(g + (255 - g) * t);
    b = Math.round(b + (255 - b) * t);
    return "rgb(" + r + "," + g + "," + b + ")";
  }

  function shade(hex, t) {
    var n = parseInt(hex.slice(1), 16);
    var r = (n >> 16) & 255; var g = (n >> 8) & 255; var b = n & 255;
    r = Math.round(r * t); g = Math.round(g * t); b = Math.round(b * t);
    return "rgb(" + r + "," + g + "," + b + ")";
  }

  function show(body) {
    if (nameEl) nameEl.textContent = body ? body.name : "The solar system";
    if (kindEl) kindEl.textContent = body ? body.kind : "Model";
    if (blurbEl) blurbEl.textContent = body
      ? body.blurb
      : "Eight planets and Pluto. Drag the model to look around, or choose a world to fly the view to it. A year at 1× is sixteen seconds for Earth.";
    if (factsEl) {
      while (factsEl.firstChild) factsEl.removeChild(factsEl.firstChild);
      var rows = body ? body.facts : [["Scale", "Distances compressed"], ["Time", "Real period ratios"]];
      for (var i = 0; i < rows.length; i++) {
        var dt = document.createElement("dt");
        dt.textContent = rows[i][0];
        var dd = document.createElement("dd");
        dd.textContent = rows[i][1];
        factsEl.appendChild(dt);
        factsEl.appendChild(dd);
      }
    }
    var picks = document.querySelectorAll(".solar-pick");
    for (var p = 0; p < picks.length; p++) {
      var on = body && picks[p].getAttribute("data-body") === body.id;
      if (on) picks[p].setAttribute("aria-pressed", "true");
      else picks[p].setAttribute("aria-pressed", "false");
    }
    if (live && body) live.textContent = "Camera on " + body.name + ".";
    if (live && !body) live.textContent = "Camera on the whole system.";
  }

  function choose(id) {
    focus = id ? byId(id) : null;
    steer = false;
    show(focus);
  }

  function syncPause() {
    if (!pauseBtn) return;
    pauseBtn.textContent = paused ? "Play" : "Pause";
    pauseBtn.setAttribute("aria-pressed", paused ? "true" : "false");
  }

  function draw(cssW, cssH) {
    var e = eye();
    var b = basis(e);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    var dpr = canvas.width / cssW;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#07080e";
    ctx.fillRect(0, 0, cssW, cssH);
    for (var i = 0; i < stars.length; i++) {
      var st = stars[i];
      ctx.globalAlpha = st.a;
      ctx.fillStyle = "#e7e1d6";
      ctx.beginPath();
      ctx.arc(st.x * cssW, st.y * cssH, st.r, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    var placed = [];
    for (var n = 0; n < bodies.length; n++) {
      var body = bodies[n];
      var p = world(body, time);
      body.at = p;
      if (body.orbit && !paused) {
        body.trail.push(p);
        if (body.trail.length > 70) body.trail.shift();
      }
      var pr = project(p, e, b, cssW, cssH);
      placed.push({ body: body, p: p, pr: pr });
    }
    placed.sort(function (a, c) { return (c.pr ? c.pr.z : 0) - (a.pr ? a.pr.z : 0); });

    for (var o = 0; o < bodies.length; o++) {
      var orb = bodies[o];
      if (!orb.orbit) continue;
      ctx.beginPath();
      var started = false;
      for (var k = 0; k <= 96; k++) {
        var ang = (k / 96) * Math.PI * 2;
        var rr = (orb.orbit * (1 - orb.e * orb.e)) / (1 + orb.e * Math.cos(ang));
        var x = Math.cos(ang) * rr;
        var z0 = Math.sin(ang) * rr;
        var pt = project({ x: x, y: Math.sin(orb.inc) * z0, z: Math.cos(orb.inc) * z0 }, e, b, cssW, cssH);
        if (!pt) { started = false; continue; }
        if (!started) { ctx.moveTo(pt.x, pt.y); started = true; }
        else ctx.lineTo(pt.x, pt.y);
      }
      ctx.strokeStyle = orb.color;
      ctx.globalAlpha = 0.28;
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.globalAlpha = 1;
      if (orb.trail.length > 1) {
        ctx.beginPath();
        var on = false;
        for (var t = 0; t < orb.trail.length; t++) {
          var tp = project(orb.trail[t], e, b, cssW, cssH);
          if (!tp) { on = false; continue; }
          if (!on) { ctx.moveTo(tp.x, tp.y); on = true; }
          else ctx.lineTo(tp.x, tp.y);
        }
        ctx.strokeStyle = orb.color;
        ctx.globalAlpha = 0.85;
        ctx.stroke();
        ctx.globalAlpha = 1;
      }
    }

    var sun = project({ x: 0, y: 0, z: 0 }, e, b, cssW, cssH);
    for (var d = 0; d < placed.length; d++) {
      var item = placed[d];
      var pr = item.pr;
      if (!pr) continue;
      var rad = Math.max(item.body.id === "sun" ? 10 : 3, item.body.radius * pr.s * 0.9);
      if (item.body.rings && item.body.id !== "sun") {
        ctx.beginPath();
        ctx.strokeStyle = "rgba(226,206,160,0.75)";
        ctx.lineWidth = Math.max(2, rad * 0.35);
        ctx.ellipse(pr.x, pr.y, rad * 2.15, rad * 0.72, item.body.tilt, 0, Math.PI * 2);
        ctx.stroke();
      }
      var gx = pr.x;
      var gy = pr.y;
      if (sun && item.body.id !== "sun") {
        var lx = sun.x - pr.x; var ly = sun.y - pr.y;
        var ll = Math.hypot(lx, ly) || 1;
        gx = pr.x + (lx / ll) * rad * 0.35;
        gy = pr.y + (ly / ll) * rad * 0.35;
      }
      var g = ctx.createRadialGradient(gx, gy, rad * 0.15, pr.x, pr.y, rad);
      g.addColorStop(0, item.body.id === "sun" ? "#fff6e4" : mix(item.body.color, 0.45));
      g.addColorStop(0.55, item.body.color);
      g.addColorStop(1, item.body.id === "sun" ? "#e09030" : shade(item.body.color, 0.35));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(pr.x, pr.y, rad, 0, Math.PI * 2);
      ctx.fill();
      if (item.body.id === "sun") {
        ctx.globalAlpha = 0.35;
        ctx.fillStyle = "#ffb45a";
        ctx.beginPath();
        ctx.arc(pr.x, pr.y, rad * 2.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = 1;
      }
      item.screen = { x: pr.x, y: pr.y, r: rad };
      ctx.fillStyle = "#e8e4d8";
      ctx.font = "12px Instrument Sans, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(item.body.name, pr.x, pr.y - rad - 8);
    }
    canvas._hit = placed;
  }

  function frame(now) {
    if (!running) return;
    var dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
    last = now;
    if (!paused) time += dt * speed;
    var goal = focus ? focus.at || { x: 0, y: 0, z: 0 } : { x: 0, y: 0, z: 0 };
    var k = 1 - Math.exp(-3.4 * dt);
    cam.lookx += (goal.x - cam.lookx) * k;
    cam.looky += (goal.y - cam.looky) * k;
    cam.lookz += (goal.z - cam.lookz) * k;
    if (!steer) {
      var want = focus ? Math.max(7, focus.radius * 7.2 + 4) : 52;
      cam.dist += (want - cam.dist) * k;
      if (!focus) cam.yaw += dt * 0.045;
    }
    var cssW = canvas.clientWidth || 320;
    var cssH = canvas.clientHeight || 240;
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    var bw = Math.max(1, Math.round(cssW * dpr));
    var bh = Math.max(1, Math.round(cssH * dpr));
    if (canvas.width !== bw || canvas.height !== bh) {
      canvas.width = bw;
      canvas.height = bh;
    }
    draw(cssW, cssH);
    if (whenEl) {
      var days = (time / YEAR) * 365.2;
      whenEl.textContent = days < 800
        ? Math.round(days).toLocaleString("en-US") + " days elapsed"
        : (days / 365.2).toLocaleString("en-US", { maximumFractionDigits: 1 }) + " years elapsed";
    }
    raf = requestAnimationFrame(frame);
  }

  function start() {
    if (running) return;
    if (document.hidden) return;
    running = true;
    last = 0;
    raf = requestAnimationFrame(frame);
  }
  function stop() {
    running = false;
    if (raf) cancelAnimationFrame(raf);
  }

  canvas.addEventListener("pointerdown", function (e) {
    dragging = true;
    moved = false;
    dragX = e.clientX;
    dragY = e.clientY;
    if (canvas.setPointerCapture) canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", function (e) {
    if (!dragging) return;
    var dx = e.clientX - dragX;
    var dy = e.clientY - dragY;
    if (dx * dx + dy * dy < 9) return;
    moved = true;
    steer = true;
    cam.yaw -= dx * 0.005;
    cam.pitch = Math.max(0.12, Math.min(1.28, cam.pitch + dy * 0.004));
    dragX = e.clientX;
    dragY = e.clientY;
  });
  function up(e) {
    if (!dragging) return;
    dragging = false;
    if (moved) return;
    var rect = canvas.getBoundingClientRect();
    var x = e.clientX - rect.left;
    var y = e.clientY - rect.top;
    var hits = canvas._hit || [];
    var best = null;
    var bestD = 1e9;
    for (var i = 0; i < hits.length; i++) {
      var h = hits[i].screen;
      if (!h) continue;
      var dx = x - h.x; var dy = y - h.y;
      var dist = Math.hypot(dx, dy);
      if (dist < Math.max(18, h.r) && dist < bestD) { best = hits[i].body; bestD = dist; }
    }
    if (best) choose(best.id);
  }
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", function () { dragging = false; });
  canvas.addEventListener("wheel", function (e) {
    e.preventDefault();
    steer = true;
    cam.dist = Math.max(3.2, Math.min(96, cam.dist * (1 + Math.sign(e.deltaY) * 0.08)));
  }, { passive: false });

  if (pauseBtn) pauseBtn.addEventListener("click", function () {
    paused = !paused;
    syncPause();
  });
  if (rate) rate.addEventListener("input", function () {
    speed = Number(rate.value) || 1;
    if (rateVal) rateVal.textContent = (Math.round(speed * 100) / 100) + "×";
  });
  if (allBtn) allBtn.addEventListener("click", function () { choose(null); });
  var picks = document.querySelectorAll(".solar-pick");
  for (var q = 0; q < picks.length; q++) {
    picks[q].addEventListener("click", function (event) {
      choose(event.currentTarget.getAttribute("data-body"));
    });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) stop();
    else start();
  });

  syncPause();
  show(null);
  start();
})();
