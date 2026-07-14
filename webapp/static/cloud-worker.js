/* Build position + per-point alpha off the main thread. Dark points on a
   light canvas — opacity encodes intensity (or chosen field). */

function fieldBounds(header, name, cols, n) {
  const b = header.bounds?.[name];
  if (b) return [b[0], b[1]];
  const col = cols[name];
  if (!col || !n) return [0, 1];
  let lo = Infinity;
  let hi = -Infinity;
  for (let i = 0; i < n; i++) {
    const v = col[i];
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  }
  if (!Number.isFinite(lo)) return [0, 1];
  return [lo, hi];
}

self.onmessage = (ev) => {
  const { buf, opacityField, recvMs } = ev.data;
  const dv = new DataView(buf);
  const hlen = dv.getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, hlen)));
  const n = header.n;
  const fields = header.fields;
  let off = 4 + hlen;
  const cols = {};
  for (const f of fields) {
    cols[f] = new Float32Array(buf, off, n);
    off += n * 4;
  }

  const field = cols[opacityField] ? opacityField : cols.intensity ? "intensity" : "z";
  const [lo, hiRaw] = fieldBounds(header, field, cols, n);
  let hi = hiRaw;
  if (hi - lo < 1e-6) hi = lo + 1;
  const inv = 1 / (hi - lo);
  const src = cols[field];

  const pos = new Float32Array(n * 3);
  const alpha = new Float32Array(n);
  const x = cols.x;
  const y = cols.y;
  const z = cols.z;

  for (let i = 0; i < n; i++) {
    const j = i * 3;
    pos[j] = x[i];
    pos[j + 1] = y[i];
    pos[j + 2] = z[i];
    let t = (src[i] - lo) * inv;
    if (t < 0) t = 0;
    else if (t > 1) t = 1;
    // Soft floor so weak returns remain faintly visible.
    alpha[i] = 0.06 + t * 0.94;
  }

  const colData = {};
  const xfer = [pos.buffer, alpha.buffer];
  for (const f of fields) {
    colData[f] = cols[f].slice();
    xfer.push(colData[f].buffer);
  }

  self.postMessage(
    { header, n, pos, alpha, cols: colData, opacityField: field, lo, hi, recvMs },
    xfer,
  );
};
