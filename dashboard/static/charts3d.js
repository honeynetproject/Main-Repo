/* 3D charts (D-432, D-434), drawn with three.js 0.187.0 from the project's npm install (served at /vendor/three, D-433).

   Progressive: the server draws a flat chart inside every [data-chart3d] host, and this module adds the 3D view only
   when WebGL works and the viewer has not chosen "Flat" (remembered under "cdp-chart-view"). Colours come only from the
   theme's custom properties (/tokens.css), read again when the theme changes. The scene is drawn on demand (a drag, a
   hover, new data, a resize), never in a loop. Live blocks are swapped every few seconds (live.js): the canvas is moved
   into the new host instead of being rebuilt, so the WebGL context lives as long as the page.

   Kinds: "heat" (sessions per hour of the last 7 days: hours across, days in depth) and "skyline" (one column per
   ATT&CK tactic, one bar per technique, coloured by severity; a click opens the sessions with that technique). */
import * as THREE from "/vendor/three/three.module.js";

const VIEW_KEY = "cdp-chart-view";
const root = document.documentElement;
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
const charts = new Map();
let mode = readMode();
let webgl = null;              // null: not tried yet; then true or false

function readMode() {
  try { return window.localStorage.getItem(VIEW_KEY) === "flat" ? "flat" : "3d"; } catch (e) { return "3d"; }
}

function token(name) {
  const c = new THREE.Color();
  const v = window.getComputedStyle(root).getPropertyValue("--" + name).trim();
  if (v) { c.setStyle(v); }
  return c;
}

/* Mix two theme colours the way CSS color-mix(in srgb) does (three.js keeps colours in linear light). */
function mix(a, b, t) {
  return a.clone().convertLinearToSRGB().lerp(b.clone().convertLinearToSRGB(), t).convertSRGBToLinear();
}

function palette() {
  const surface = token("surface"), text = token("text");
  return {
    surface, text, accent: token("accent"), blood: token("blood"), warn: token("warn"), tint: token("tint"),
    low: token("chart-2"), track: mix(surface, text, 0.1), ground: mix(surface, text, 0.05),
  };
}

/* A unit box whose faces carry shade factors (top 1, sides darker): with a per-bar instance colour from the theme, the
   top face shows the token colour exactly and the sides read as depth, without lights. */
function shadedBox() {
  const g = new THREE.BoxGeometry(1, 1, 1);
  g.translate(0, 0.5, 0);                                   // grows from the floor
  const shade = [0.78, 0.78, 1, 0.6, 0.9, 0.66];            // +x, -x, +y (top), -y, +z, -z
  const cols = [];
  for (let f = 0; f < 6; f += 1) { for (let v = 0; v < 4; v += 1) { cols.push(shade[f], shade[f], shade[f]); } }
  g.setAttribute("color", new THREE.Float32BufferAttribute(cols, 3));
  return g;
}

function canWebGL() {
  if (webgl === null) {
    try {
      const c = document.createElement("canvas");
      webgl = !!(window.WebGL2RenderingContext && c.getContext("webgl2"));
    } catch (e) { webgl = false; }
  }
  return webgl;
}

class Chart {
  constructor(host) {
    this.key = host.getAttribute("data-chart3d");
    this.stage = document.createElement("div");
    this.stage.className = "chart3d-stage";
    this.labels = document.createElement("div");
    this.labels.className = "chart3d-labels";
    this.labels.setAttribute("aria-hidden", "true");
    this.tip = document.createElement("div");
    this.tip.className = "chart3d-tip";
    this.tip.setAttribute("role", "status");
    this.tip.hidden = true;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.canvas = this.renderer.domElement;
    this.canvas.className = "chart3d-canvas";
    this.canvas.tabIndex = 0;
    this.canvas.setAttribute("role", "img");
    this.stage.append(this.canvas, this.labels, this.tip);
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(30, 2, 0.1, 400);
    this.theta = -0.62;
    this.phi = 0.78;
    this.mesh = null;
    this.ground = null;
    this.items = [];
    this.heights = [];
    this.hover = -1;
    this.pending = false;
    this.raycaster = new THREE.Raycaster();
    this.box = shadedBox();
    this.material = new THREE.MeshBasicMaterial({ vertexColors: true });
    this.bindInput();
    new ResizeObserver(() => this.resize()).observe(this.stage);
    this.attach(host);
  }

  attach(host) {
    this.host = host;
    host.appendChild(this.stage);
    this.title = host.getAttribute("data-chart3d-title") || "Chart";
    this.canvas.setAttribute("aria-label", this.title + ", 3D view. The Flat view and the numbers below show the same values.");
    let data = null;
    try { data = JSON.parse(host.getAttribute("data-chart3d-data") || "null"); } catch (e) { data = null; }
    const sig = JSON.stringify(data);
    if (data && sig !== this.sig) { this.sig = sig; this.setData(data); }
    this.showMode();
  }

  setData(data) {
    if (!this.data) {                                         // a starting angle per kind; the viewer turns it from there
      this.theta = data.kind === "skyline" ? -0.38 : -0.42;
      this.phi = data.kind === "skyline" ? 0.52 : 0.72;
    }
    this.data = data;
    const items = data.kind === "skyline" ? this.skylineItems(data) : this.heatItems(data);
    const first = !this.mesh;
    if (!this.mesh || this.mesh.count !== items.length) {
      if (this.mesh) { this.scene.remove(this.mesh); this.mesh.dispose(); }
      this.mesh = new THREE.InstancedMesh(this.box, this.material, Math.max(items.length, 1));
      this.mesh.count = items.length;
      this.scene.add(this.mesh);
      this.heights = items.map(() => 0);
    }
    this.items = items;
    this.layoutGround();
    this.makeLabels();
    this.recolor();
    this.grow(first ? 700 : 300);
  }

  heatItems(d) {
    const out = [], max = d.max || 0;
    d.rows.forEach((day, r) => {
      d.cols.forEach((hour, c) => {
        const n = (d.values[r] || [])[c] || 0;
        const next = String((parseInt(hour, 10) + 1) % 24).padStart(2, "0");
        out.push({ x: c, z: r, h: n ? 0.25 + 4.75 * n / max : 0.05, n, level: max ? n / max : 0,
          tipValue: n + (n === 1 ? " session" : " sessions"), tipText: day + ", " + hour + ":00 to " + next + ":00 UTC",
          href: null });
      });
    });
    this.span = { x: d.cols.length, z: d.rows.length, gapX: 1, gapZ: 1, foot: 0.8 };
    return out;
  }

  skylineItems(d) {
    const max = d.max || 1;
    const depth = Math.max(1, ...d.bars.map((b) => b.z + 1));
    this.span = { x: d.tactics.length, z: depth, gapX: 1.7, gapZ: 1.15, foot: 0.86 };
    return d.bars.map((b) => ({
      x: b.x, z: b.z, h: 0.2 + 4.8 * b.n / max, n: b.n, kind: b.kind,
      tipValue: b.n + (b.n === 1 ? " session" : " sessions"),
      tipText: b.id + " " + b.name + ". " + b.tactic + ", " + b.severity + ". Click for the sessions.",
      href: "/sessions?technique=" + encodeURIComponent(b.id),
    }));
  }

  position(it) {
    const s = this.span;
    return [(it.x - (s.x - 1) / 2) * s.gapX, ((s.z - 1) / 2 - it.z) * s.gapZ];
  }

  layoutGround() {
    const s = this.span;
    if (this.ground) { this.scene.remove(this.ground); this.ground.geometry.dispose(); }
    const g = new THREE.BoxGeometry(s.x * s.gapX + 0.6, 0.04, s.z * s.gapZ + 0.6);
    g.translate(0, -0.03, 0);
    this.groundMat = this.groundMat || new THREE.MeshBasicMaterial();
    this.ground = new THREE.Mesh(g, this.groundMat);
    this.scene.add(this.ground);
  }

  makeLabels() {
    this.labels.textContent = "";
    this.anchors = [];
    const d = this.data, s = this.span;
    const add = (text, x, y, z, cls) => {
      const el = document.createElement("span");
      el.className = "chart3d-label " + cls;
      el.textContent = text;
      this.labels.appendChild(el);
      this.anchors.push({ el, p: new THREE.Vector3(x, y, z) });
    };
    if (d.kind === "skyline") {
      d.tactics.forEach((t, i) => {
        const [x] = this.position({ x: i, z: 0 });
        add(t, x, 0, ((s.z - 1) / 2) * s.gapZ + 1.1, "is-axis");
      });
    } else {
      d.rows.forEach((day, r) => {
        const [x, z] = this.position({ x: 0, z: r });
        add(day, x - 1.3, 0, z, "is-axis is-end");
      });
      d.cols.forEach((hour, c) => {
        if (c % 3) { return; }
        const [x, z] = this.position({ x: c, z: d.rows.length - 1 });
        add(hour + ":00", x, 0, z + 1.2, "is-axis");
      });
    }
  }

  recolor() {
    const p = palette();
    this.colors = this.items.map((it) => {
      if (this.data.kind === "skyline") { return it.kind === "crit" ? p.blood : it.kind === "warn" ? p.warn : p.low; }
      return it.n ? mix(p.tint, p.accent, 0.35 + 0.65 * it.level) : p.track;
    });
    this.hoverTone = p.text;
    this.groundMat.color.copy(p.ground);
    this.items.forEach((it, i) => this.mesh.setColorAt(i, this.colors[i]));
    if (this.mesh.instanceColor) { this.mesh.instanceColor.needsUpdate = true; }
    this.paintHover();
    this.render();
  }

  grow(ms) {
    const from = this.heights.slice(), to = this.items.map((it) => it.h);
    const start = performance.now(), dur = reduced.matches ? 0 : ms;
    const step = (now) => {
      const t = dur ? Math.min(1, (now - start) / dur) : 1;
      const e = 1 - Math.pow(1 - t, 3);
      this.heights = to.map((h, i) => (from[i] || 0) + (h - (from[i] || 0)) * e);
      this.placeBars();
      this.draw();
      if (t < 1) { window.requestAnimationFrame(step); }
    };
    window.requestAnimationFrame(step);
  }

  placeBars() {
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), foot = this.span.foot;
    this.items.forEach((it, i) => {
      const [x, z] = this.position(it);
      m.compose(new THREE.Vector3(x, 0, z), q, new THREE.Vector3(foot, Math.max(this.heights[i], 0.001), foot));
      this.mesh.setMatrixAt(i, m);
    });
    this.mesh.instanceMatrix.needsUpdate = true;
    this.mesh.computeBoundingSphere();
  }

  resize() {
    const w = this.stage.clientWidth;
    if (!w) { return; }
    const ratio = this.data && this.data.kind === "skyline" ? 0.44 : 0.46;
    const h = Math.round(Math.max(w < 480 ? 210 : 260, Math.min(470, w * ratio)));
    this.stage.style.height = h + "px";
    this.renderer.setSize(w, h, true);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.render();
  }

  render() {
    if (this.pending) { return; }
    this.pending = true;
    window.requestAnimationFrame(() => { this.pending = false; this.draw(); });
  }

  /* Frame the scene: the camera looks at the middle of the box that holds the grid, the tallest bar and the axis
     labels, from the current angle, at the smallest distance that keeps that box inside the view; the view is then
     shifted so the box sits in the middle. Done on every draw, so turning never pushes the chart out of the card. */
  fit() {
    const s = this.span, top = Math.max(1, ...this.items.map((it) => it.h));
    const narrow = this.camera.aspect < 1.3 ? 1.7 : 1;      // labels take a larger share of a narrow view
    const lx = (this.data.kind === "skyline" ? 0.6 : 2.6) * narrow, lz = (this.data.kind === "skyline" ? 1.8 : 1.6) * narrow;
    const hx = s.x * s.gapX / 2 + lx, hz = s.z * s.gapZ / 2 + lz, pts = [];
    [-hx, hx].forEach((x) => [-hz, hz].forEach((z) => pts.push(new THREE.Vector3(x, 0, z))));
    this.items.forEach((it) => { const [x, z] = this.position(it); pts.push(new THREE.Vector3(x, it.h, z)); });
    const target = new THREE.Vector3(0, top / 4, 0);
    const dir = new THREE.Vector3(Math.cos(this.phi) * Math.sin(this.theta), Math.sin(this.phi), Math.cos(this.phi) * Math.cos(this.theta));
    const cam = this.camera, v = new THREE.Vector3();
    cam.clearViewOffset();
    const extent = (dist) => {
      cam.position.copy(target).addScaledVector(dir, dist);
      cam.lookAt(target);
      cam.updateMatrixWorld();
      let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
      pts.forEach((p) => { v.copy(p).project(cam); x0 = Math.min(x0, v.x); x1 = Math.max(x1, v.x); y0 = Math.min(y0, v.y); y1 = Math.max(y1, v.y); });
      return { w: (x1 - x0) / 2, h: (y1 - y0) / 2, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 };
    };
    let lo = 2, hi = 600;
    for (let i = 0; i < 28; i += 1) {
      const mid = (lo + hi) / 2, e = extent(mid);
      if (e.w <= 0.92 && e.h <= 0.84) { hi = mid; } else { lo = mid; }
    }
    const e = extent(hi), W = this.stage.clientWidth || 1, H = this.stage.clientHeight || 1;
    cam.setViewOffset(W, H, e.cx * W / 2, -e.cy * H / 2, W, H);
    cam.updateProjectionMatrix();
  }

  draw() {
    if (!this.mesh || !this.stage.isConnected || !this.stage.clientWidth) { return; }
    this.fit();
    this.renderer.render(this.scene, this.camera);
    this.placeLabels();
  }

  placeLabels() {
    const w = this.stage.clientWidth, h = this.stage.clientHeight, v = new THREE.Vector3();
    const taken = [];
    (this.anchors || []).forEach((a) => {
      v.copy(a.p).project(this.camera);
      const x = (v.x + 1) / 2 * w, y = (1 - v.y) / 2 * h;
      a.el.style.left = x.toFixed(1) + "px";
      a.el.style.top = y.toFixed(1) + "px";
      const half = (a.el.offsetWidth || 40) / 2 + 4, left = a.el.classList.contains("is-end") ? x - 2 * half : x - half;
      const clash = taken.some((b) => Math.abs(b.y - y) < 14 && left < b.right && left + 2 * half > b.left);
      a.el.hidden = clash || v.z > 1;
      if (!a.el.hidden) { taken.push({ left, right: left + 2 * half, y }); }
    });
  }

  pick(ev) {
    const rect = this.canvas.getBoundingClientRect();
    const p = new THREE.Vector2((ev.clientX - rect.left) / rect.width * 2 - 1, -((ev.clientY - rect.top) / rect.height) * 2 + 1);
    this.raycaster.setFromCamera(p, this.camera);
    const hit = this.raycaster.intersectObject(this.mesh, false)[0];
    return hit && hit.instanceId !== undefined ? hit.instanceId : -1;
  }

  paintHover() {
    this.items.forEach((it, i) => {
      if (this.colors) { this.mesh.setColorAt(i, i === this.hover ? mix(this.colors[i], this.hoverTone, 0.28) : this.colors[i]); }
    });
    if (this.mesh.instanceColor) { this.mesh.instanceColor.needsUpdate = true; }
  }

  showTip(i, ev) {
    if (i < 0) { this.tip.hidden = true; this.canvas.style.cursor = ""; return; }
    const it = this.items[i];
    this.tip.textContent = "";
    const strong = document.createElement("strong");
    strong.textContent = it.tipValue;
    const span = document.createElement("span");
    span.textContent = it.tipText;
    this.tip.append(strong, span);
    this.tip.hidden = false;
    const rect = this.stage.getBoundingClientRect();
    const x = Math.min(ev.clientX - rect.left + 14, rect.width - this.tip.offsetWidth - 6);
    const y = Math.max(6, ev.clientY - rect.top - this.tip.offsetHeight - 10);
    this.tip.style.transform = "translate(" + Math.max(6, x).toFixed(0) + "px," + y.toFixed(0) + "px)";
    this.canvas.style.cursor = it.href ? "pointer" : "";
  }

  bindInput() {
    let drag = null;
    this.canvas.addEventListener("pointerdown", (ev) => {
      drag = { x: ev.clientX, y: ev.clientY, moved: 0, theta: this.theta, phi: this.phi };
      this.canvas.setPointerCapture(ev.pointerId);
    });
    this.canvas.addEventListener("pointermove", (ev) => {
      if (drag) {
        const dx = ev.clientX - drag.x, dy = ev.clientY - drag.y;
        drag.moved = Math.max(drag.moved, Math.abs(dx) + Math.abs(dy));
        this.theta = drag.theta - dx * 0.008;
        if (ev.pointerType === "mouse") { this.phi = Math.max(0.28, Math.min(1.25, drag.phi + dy * 0.006)); }
        this.tip.hidden = true;
        this.render();
        return;
      }
      const i = this.pick(ev);
      if (i !== this.hover) { this.hover = i; this.paintHover(); this.render(); }
      this.showTip(i, ev);
    });
    const end = (ev) => {
      if (!drag) { return; }
      const click = drag.moved < 5;
      drag = null;
      if (click) {
        const i = this.pick(ev);
        if (i >= 0 && this.items[i].href) { window.location.assign(this.items[i].href); }
      }
    };
    this.canvas.addEventListener("pointerup", end);
    this.canvas.addEventListener("pointercancel", () => { drag = null; });
    this.canvas.addEventListener("pointerleave", () => {
      if (drag) { return; }
      this.hover = -1; this.paintHover(); this.showTip(-1); this.render();
    });
    this.canvas.addEventListener("keydown", (ev) => {
      const turn = { ArrowLeft: [0.12, 0], ArrowRight: [-0.12, 0], ArrowUp: [0, 0.08], ArrowDown: [0, -0.08] }[ev.key];
      if (!turn) { return; }
      ev.preventDefault();
      this.theta += turn[0];
      this.phi = Math.max(0.28, Math.min(1.25, this.phi + turn[1]));
      this.render();
    });
  }

  showMode() {
    const on = mode === "3d";
    this.host.classList.toggle("is-3d", on);
    this.stage.hidden = !on;
    if (on) { this.resize(); }
  }
}

function markToggles() {
  document.querySelectorAll("[data-view-toggle]").forEach((g) => {
    g.hidden = !webgl;
    g.querySelectorAll("[data-view]").forEach((b) => b.setAttribute("aria-pressed", b.getAttribute("data-view") === mode ? "true" : "false"));
  });
}

function scan() {
  if (!canWebGL()) { markToggles(); return; }
  document.querySelectorAll("[data-chart3d]").forEach((host) => {
    const key = host.getAttribute("data-chart3d");
    const chart = charts.get(key);
    if (chart) {
      if (chart.host !== host) { chart.attach(host); }
      return;
    }
    try {
      charts.set(key, new Chart(host));
    } catch (e) {
      webgl = false;                                         // the flat chart stays; say nothing more than the toggle going away
    }
  });
  markToggles();
}

document.addEventListener("click", (ev) => {
  const b = ev.target.closest && ev.target.closest("[data-view-toggle] [data-view]");
  if (!b) { return; }
  mode = b.getAttribute("data-view") === "flat" ? "flat" : "3d";
  try { window.localStorage.setItem(VIEW_KEY, mode); } catch (e) { /* the choice applies to this page only */ }
  charts.forEach((c) => c.showMode());
  markToggles();
});
document.addEventListener("cdp:live-swapped", scan);
new MutationObserver(() => charts.forEach((c) => c.recolor())).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => charts.forEach((c) => c.recolor()));
scan();
