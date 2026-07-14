import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const POINT_COLOR = new THREE.Color(0x1c1917);
const BG_COLOR = 0xf7f6f3;
const AX = { x: "axis-x", y: "axis-y", z: "axis-z", w: "axis-w" };

function wallMs() {
  return Math.round(performance.timeOrigin + performance.now());
}

function latencyFromBridge(bridgeMs) {
  if (bridgeMs == null) return null;
  return Math.max(0, wallMs() - bridgeMs);
}

function setLatency(id, ms) {
  const el = document.getElementById(id);
  const num = el.querySelector(".latency-num");
  if (ms == null) {
    num.textContent = "—";
    el.className = "latency-card";
    return;
  }
  num.textContent = `${ms}`;
  el.className = "latency-card " + (ms < 80 ? "good" : ms < 250 ? "mid" : "bad");
}

function rateCounter(windowMs = 2000) {
  const times = [];
  return {
    tick(now = performance.now()) {
      times.push(now);
      const cut = now - windowMs;
      while (times.length && times[0] < cut) times.shift();
      return times.length / (windowMs / 1000);
    },
  };
}
const cloudRate = rateCounter();
const camRate = rateCounter();
const imuRate = rateCounter();

// ---------------------------------------------------------------------------
// Point cloud
// ---------------------------------------------------------------------------
const cloudEl = document.getElementById("cloud");
const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance", alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setClearColor(BG_COLOR, 1);
cloudEl.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(BG_COLOR);

const camera = new THREE.PerspectiveCamera(58, 1, 0.1, 5000);
camera.up.set(0, 0, 1);
camera.position.set(0, -26, 16);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.06;
controls.target.set(0, 0, 2);

const grid = new THREE.GridHelper(100, 30, 0xd6d3cd, 0xe7e5e4);
grid.rotation.x = Math.PI / 2;
grid.material.opacity = 0.55;
grid.material.transparent = true;
scene.add(grid);

let pointSize = 1.4;
const material = new THREE.ShaderMaterial({
  transparent: true,
  depthWrite: false,
  blending: THREE.NormalBlending,
  uniforms: {
    uColor: { value: POINT_COLOR },
    uSize: { value: pointSize * (window.devicePixelRatio || 1) },
  },
  vertexShader: `
    attribute float alpha;
    varying float vAlpha;
    uniform float uSize;
    void main() {
      vAlpha = alpha;
      vec4 mv = modelViewMatrix * vec4(position, 1.0);
      gl_Position = projectionMatrix * mv;
      gl_PointSize = uSize;
    }
  `,
  fragmentShader: `
    uniform vec3 uColor;
    varying float vAlpha;
    void main() {
      vec2 d = gl_PointCoord - vec2(0.5);
      float r = dot(d, d);
      if (r > 0.25) discard;
      float edge = smoothstep(0.25, 0.08, r);
      gl_FragColor = vec4(uColor, vAlpha * edge);
    }
  `,
});

const geometry = new THREE.BufferGeometry();
const cloudPoints = new THREE.Points(geometry, material);
cloudPoints.frustumCulled = false;
scene.add(cloudPoints);

let posBuf = null;
let alphaBuf = null;
let capacity = 0;
let opacityField = "intensity";
let latestCloud = null;
let storedCloud = null;
let pendingCloudBuf = null;
let workerBusy = false;

const worker = new Worker("/static/cloud-worker.js");
worker.onmessage = (ev) => {
  workerBusy = false;
  latestCloud = ev.data;
  storedCloud = ev.data;
  if (pendingCloudBuf) {
    dispatchToWorker(pendingCloudBuf);
    pendingCloudBuf = null;
  }
};

function dispatchToWorker(buf) {
  workerBusy = true;
  worker.postMessage({ buf, opacityField, recvMs: performance.now() }, [buf]);
}

function rebuildAlpha() {
  if (!storedCloud || !alphaBuf) return;
  const { cols, n, header } = storedCloud;
  const field = cols[opacityField] ? opacityField : cols.intensity ? "intensity" : "z";
  const b = header.bounds?.[field];
  let lo = b?.[0] ?? 0;
  let hi = b?.[1] ?? 1;
  if (hi - lo < 1e-6) hi = lo + 1;
  const inv = 1 / (hi - lo);
  const src = cols[field];
  for (let i = 0; i < n; i++) {
    let t = (src[i] - lo) * inv;
    if (t < 0) t = 0;
    else if (t > 1) t = 1;
    alphaBuf[i] = 0.06 + t * 0.94;
  }
  geometry.attributes.alpha.needsUpdate = true;
  document.getElementById("legend-field").textContent = field;
}

function applyCloudFrame(data) {
  const { header, n, pos, alpha } = data;
  if (n > capacity) {
    capacity = n;
    posBuf = new Float32Array(n * 3);
    alphaBuf = new Float32Array(n);
    geometry.setAttribute("position", new THREE.BufferAttribute(posBuf, 3));
    geometry.setAttribute("alpha", new THREE.BufferAttribute(alphaBuf, 1));
  }
  posBuf.set(pos);
  alphaBuf.set(alpha);
  geometry.setDrawRange(0, n);
  geometry.attributes.position.needsUpdate = true;
  geometry.attributes.alpha.needsUpdate = true;
  document.getElementById("cloud-count").textContent =
    `${n.toLocaleString()} / ${header.total_points.toLocaleString()}`;
  document.getElementById("scan-rate").textContent = `${cloudRate.tick().toFixed(1)} Hz`;
  document.getElementById("legend-field").textContent = data.opacityField || opacityField;
  setLatency("lat-cloud", latencyFromBridge(header.bridge_ms));
  populateOpacityFields(header.fields);
}

function onCloudBuffer(buf) {
  const dv = new DataView(buf);
  const hlen = dv.getUint32(0, true);
  try {
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hlen)));
    setLatency("lat-cloud", latencyFromBridge(header.bridge_ms));
    populateOpacityFields(header.fields);
  } catch (_) { /* ignore */ }
  if (workerBusy) {
    pendingCloudBuf = buf;
    return;
  }
  dispatchToWorker(buf);
}

document.getElementById("opacity-field").addEventListener("change", (e) => {
  opacityField = e.target.value;
  rebuildAlpha();
});
document.getElementById("point-size").addEventListener("input", (e) => {
  pointSize = parseFloat(e.target.value);
  material.uniforms.uSize.value = pointSize * Math.min(window.devicePixelRatio || 1, 2);
});

function populateOpacityFields(fields) {
  const sel = document.getElementById("opacity-field");
  if (sel.options.length) return;
  const preferred = ["intensity", "reflectivity", "range", "z", "ambient"];
  const ordered = preferred.filter((f) => fields.includes(f));
  for (const f of fields) if (!ordered.includes(f)) ordered.push(f);
  for (const f of ordered) {
    const opt = document.createElement("option");
    opt.value = f;
    opt.textContent = f;
    if (f === opacityField) opt.selected = true;
    sel.appendChild(opt);
  }
}

function resize() {
  const w = cloudEl.clientWidth;
  const h = cloudEl.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  material.uniforms.uSize.value = pointSize * Math.min(window.devicePixelRatio || 1, 2);
}
new ResizeObserver(resize).observe(cloudEl);
resize();

// ---------------------------------------------------------------------------
// IMU axis cells + sparklines
// ---------------------------------------------------------------------------
const axisCells = {};

function buildAxisGrid(containerId, axes) {
  const el = document.getElementById(containerId);
  el.innerHTML = "";
  if (axes.length === 4) el.classList.add("cols-4");
  axisCells[containerId] = {};
  for (const ax of axes) {
    const cell = document.createElement("div");
    cell.className = "axis-cell";
    cell.innerHTML =
      `<span class="axis-name ${ax}">${ax.toUpperCase()}</span>` +
      `<span class="axis-val mono" data-axis="${ax}">—</span>`;
    el.appendChild(cell);
    axisCells[containerId][ax] = cell.querySelector(".axis-val");
  }
}

buildAxisGrid("imu-accel", ["x", "y", "z"]);
buildAxisGrid("imu-gyro", ["x", "y", "z"]);
buildAxisGrid("imu-orient", ["x", "y", "z", "w"]);

function setAxisValues(containerId, values) {
  const cells = axisCells[containerId];
  const parent = document.getElementById(containerId);
  for (const [ax, val] of Object.entries(values)) {
    const cell = cells[ax];
    if (!cell) continue;
    cell.textContent = fmt(val);
    cell.parentElement.classList.remove("flash");
    void cell.parentElement.offsetWidth;
    cell.parentElement.classList.add("flash");
  }
}

function makeSparkline(elId, colors) {
  const el = document.getElementById(elId);
  const series = colors.map(([label, stroke]) => ({ label, stroke, width: 1.5 }));
  const opts = {
    width: el.clientWidth || 320,
    height: 52,
    pxAlign: false,
    cursor: { show: false },
    legend: { show: false },
    scales: { x: { time: false } },
    axes: [{ show: false }, { show: false }],
    series: [{ label: "t" }, ...series],
  };
  const data = [[], ...series.map(() => [])];
  const plot = new uPlot(opts, data, el);
  new ResizeObserver(() => {
    if (el.clientWidth > 0) plot.setSize({ width: el.clientWidth, height: 52 });
  }).observe(el);
  return { plot, data, dirty: false };
}

const SPARK_WINDOW = 120;
const imuAccelSpark = makeSparkline("chart-imu-accel", [
  ["x", "#2563eb"], ["y", "#059669"], ["z", "#dc2626"],
]);
const imuGyroSpark = makeSparkline("chart-imu-gyro", [
  ["x", "#2563eb"], ["y", "#059669"], ["z", "#dc2626"],
]);

function sparkPush(chart, t, values) {
  chart.data[0].push(t);
  values.forEach((v, i) => chart.data[i + 1].push(v));
  if (chart.data[0].length > SPARK_WINDOW) chart.data.forEach((a) => a.shift());
  chart.dirty = true;
}

// ---------------------------------------------------------------------------
// Drawer charts — fixed-width viewport, sliding time window on x
// ---------------------------------------------------------------------------
const HISTORY_SEC = 20;

let masterT = 0;
let lastStamp = null;

function advance(stamp) {
  if (lastStamp !== null) {
    let d = stamp - lastStamp;
    if (d < 0 || d > 0.5) d = 0.01;
    masterT += d;
  }
  lastStamp = stamp;
  return masterT;
}

function historyXRange(u) {
  const xs = u.data[0];
  if (!xs.length) return [0, HISTORY_SEC];
  const latest = xs[xs.length - 1];
  const min = Math.max(0, latest - HISTORY_SEC);
  return latest > min ? [min, latest] : [0, HISTORY_SEC];
}

function trimHistory(chart, t) {
  const minT = t - HISTORY_SEC;
  while (chart.data[0].length && chart.data[0][0] < minT) {
    chart.data.forEach((a) => a.shift());
  }
}

function syncHistoryScale(chart) {
  const xs = chart.data[0];
  if (!xs.length) return;
  const latest = xs[xs.length - 1];
  chart.plot.setScale("x", {
    min: Math.max(0, latest - HISTORY_SEC),
    max: latest,
  });
}

function makeChart(elId, series) {
  const el = document.getElementById(elId);
  const opts = {
    width: el.clientWidth || 280,
    height: 110,
    pxAlign: false,
    cursor: { drag: { x: false, y: false } },
    legend: { live: true },
    scales: {
      x: {
        time: false,
        range: historyXRange,
      },
    },
    axes: [
      {
        stroke: "#a8a29e",
        grid: { stroke: "#0000000a" },
        values: (_u, splits) => splits.map((v) => `${v.toFixed(1)}s`),
      },
      { stroke: "#a8a29e", grid: { stroke: "#0000000a" } },
    ],
    series: [{ label: "t" }, ...series],
  };
  const data = [[], ...series.map(() => [])];
  const plot = new uPlot(opts, data, el);
  new ResizeObserver(() => {
    if (el.clientWidth > 0) plot.setSize({ width: el.clientWidth, height: 110 });
  }).observe(el);
  return { plot, data, dirty: false, el };
}

const accel = makeChart("chart-accel", [
  { label: "ax", stroke: "#2563eb" }, { label: "ay", stroke: "#059669" }, { label: "az", stroke: "#dc2626" },
]);
const gyro = makeChart("chart-gyro", [
  { label: "wx", stroke: "#2563eb" }, { label: "wy", stroke: "#059669" }, { label: "wz", stroke: "#dc2626" },
]);
const cloudCh = makeChart("chart-cloud", [
  { label: "intensity", stroke: "#2563eb" }, { label: "reflectivity", stroke: "#7c3aed" }, { label: "ambient", stroke: "#059669" },
]);

const drawerCharts = [accel, gyro, cloudCh];

function push(chart, t, values) {
  chart.data[0].push(t);
  values.forEach((v, i) => chart.data[i + 1].push(v));
  trimHistory(chart, t);
  chart.dirty = true;
}

function resizeDrawerCharts() {
  for (const ch of drawerCharts) {
    if (ch.el.clientWidth > 0) ch.plot.setSize({ width: ch.el.clientWidth, height: 110 });
  }
}

function fmt(v) {
  if (v == null) return "—";
  if (typeof v !== "number") return String(v);
  if (Math.abs(v) >= 1000 || (v !== 0 && Math.abs(v) < 0.01)) return v.toExponential(2);
  return v.toFixed(3);
}

function metaList(el, pairs) {
  el.innerHTML = pairs.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}

const tfRows = new Map();
function updateTf(childName, d) {
  tfRows.set(childName, d);
  const body = document.getElementById("tf-body");
  body.innerHTML = "";
  for (const [, t] of tfRows) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      `<td>${t.frame_id}</td><td>${t.child_frame_id}</td>` +
      `<td>${fmt(t.trans_x)}, ${fmt(t.trans_y)}, ${fmt(t.trans_z)}</td>` +
      `<td>${fmt(t.rot_x)}, ${fmt(t.rot_y)}, ${fmt(t.rot_z)}, ${fmt(t.rot_w)}</td>`;
    body.appendChild(tr);
  }
}

function updateCamera(d, relayMs) {
  if (d.jpeg) {
    const img = document.getElementById("camera");
    img.src = d.jpeg;
    img.alt = `Frame ${d.width}×${d.height}`;
    const vp = document.getElementById("cam-viewport");
    vp.classList.remove("flash");
    void vp.offsetWidth;
    vp.classList.add("flash");
    setTimeout(() => vp.classList.remove("flash"), 150);
  }
  metaList(document.getElementById("camera-meta"), [
    ["Resolution", `${d.width} × ${d.height}`],
    ["Encoding", d.encoding],
    ["Frame", d.frame_id],
  ]);
  document.getElementById("cam-fps").textContent = `${camRate.tick().toFixed(1)} fps`;
  setLatency("lat-cam", latencyFromBridge(d.bridge_ms ?? relayMs));
}

function updateCamInfo(d) {
  metaList(document.getElementById("caminfo"), [
    ["Resolution", `${d.width} × ${d.height}`],
    ["Model", d.distortion_model],
    ["fx / fy", `${fmt(d.k_0)} / ${fmt(d.k_4)}`],
    ["cx / cy", `${fmt(d.k_2)} / ${fmt(d.k_5)}`],
  ]);
}

function updateImuLive(d, relayMs) {
  setAxisValues("imu-accel", {
    x: d.linear_acceleration_x,
    y: d.linear_acceleration_y,
    z: d.linear_acceleration_z,
  });
  setAxisValues("imu-gyro", {
    x: d.angular_velocity_x,
    y: d.angular_velocity_y,
    z: d.angular_velocity_z,
  });
  setAxisValues("imu-orient", {
    x: d.orientation_x,
    y: d.orientation_y,
    z: d.orientation_z,
    w: d.orientation_w,
  });
  document.getElementById("imu-rate").textContent = `${imuRate.tick().toFixed(0)} Hz`;
  setLatency("lat-imu", latencyFromBridge(d.bridge_ms ?? relayMs));
}

// ---------------------------------------------------------------------------
// WebSocket — JSON telemetry and point cloud on separate connections so an
// in-flight ~8 MB cloud frame never blocks IMU on the JSON socket.
// ---------------------------------------------------------------------------
const dot = document.getElementById("conn-dot");
const statusEl = document.getElementById("status");

function connectSockets() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const host = `${proto}://${location.host}`;

  const wsJson = new WebSocket(`${host}/ws`);
  const wsCloud = new WebSocket(`${host}/ws/cloud`);
  wsCloud.binaryType = "arraybuffer";

  let jsonOpen = false;
  let cloudOpen = false;

  function updateStatus() {
    if (jsonOpen && cloudOpen) {
      dot.className = "conn-dot ok";
      statusEl.textContent = "connected";
    } else {
      dot.className = "conn-dot bad";
      statusEl.textContent = "connecting…";
    }
  }

  function scheduleReconnect() {
    dot.className = "conn-dot bad";
    statusEl.textContent = "reconnecting…";
    setTimeout(connectSockets, 800);
  }

  wsJson.onopen = () => { jsonOpen = true; updateStatus(); };
  wsCloud.onopen = () => { cloudOpen = true; updateStatus(); };

  wsJson.onclose = () => {
    jsonOpen = false;
    wsCloud.close();
    scheduleReconnect();
  };
  wsCloud.onclose = () => {
    cloudOpen = false;
    if (wsJson.readyState === WebSocket.OPEN) wsJson.close();
  };

  wsJson.onerror = () => wsJson.close();
  wsCloud.onerror = () => wsCloud.close();

  wsJson.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    route(msg.topic, msg.data, msg.relay_ms);
  };

  wsCloud.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) onCloudBuffer(ev.data);
  };
}

function route(topic, d, relayMs) {
  if (topic === "robot/ouster/imu") {
    const t = advance(d.stamp);
    const acc = [d.linear_acceleration_x, d.linear_acceleration_y, d.linear_acceleration_z];
    const gyr = [d.angular_velocity_x, d.angular_velocity_y, d.angular_velocity_z];
    push(accel, t, acc);
    push(gyro, t, gyr);
    sparkPush(imuAccelSpark, t, acc);
    sparkPush(imuGyroSpark, t, gyr);
    updateImuLive(d, relayMs);
  } else if (topic === "robot/ouster/points") {
    push(cloudCh, masterT, [d.intensity_mean, d.reflectivity_mean, d.ambient_mean]);
  } else if (topic === "robot/rgb/image_raw") {
    updateCamera(d, relayMs);
  } else if (topic === "robot/rgb/camera_info") {
    updateCamInfo(d);
  } else if (topic.startsWith("robot/tf_static/")) {
    updateTf(d.child_frame_id, d);
  }
}

document.getElementById("toggle-diag").addEventListener("click", (e) => {
  const panel = document.getElementById("diag");
  const open = panel.hidden;
  panel.hidden = !open;
  e.currentTarget.setAttribute("aria-expanded", String(open));
  if (open) requestAnimationFrame(resizeDrawerCharts);
});

(function animate() {
  requestAnimationFrame(animate);
  if (latestCloud) {
    applyCloudFrame(latestCloud);
    latestCloud = null;
  }
  for (const ch of [accel, gyro, cloudCh, imuAccelSpark, imuGyroSpark]) {
    if (ch.dirty) {
      ch.plot.setData(ch.data);
      if (drawerCharts.includes(ch)) syncHistoryScale(ch);
      ch.dirty = false;
    }
  }
  controls.update();
  renderer.render(scene, camera);
})();

connectSockets();
