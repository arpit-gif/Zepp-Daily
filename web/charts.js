/* Small SVG chart kit: line (with optional normal-range band), bars, stacked bars, sparkline, ring.
 * Every plotted chart has a hover/touch layer: crosshair + tooltip for lines, per-bar tooltip for bars. */
(() => {
  const NS = "http://www.w3.org/2000/svg";
  const tip = () => document.getElementById("tip");
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const isNum = (v) => typeof v === "number" && isFinite(v);

  function showTip(x, y, html) { const t = tip(); t.innerHTML = html; t.style.left = x + "px"; t.style.top = y + "px"; t.hidden = false; }
  function hideTip() { tip().hidden = true; }

  function niceTicks(lo, hi, n = 3) {
    const span = hi - lo || 1, step0 = span / n, mag = 10 ** Math.floor(Math.log10(step0));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= n + 0.5) || mag * 10;
    const out = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6));
    return out;
  }

  /* opts: labels[], values[], color, fmt(v), xfmt(label), band:{lo,hi}, invert (lower is up), height, area */
  function line(el, o) {
    const vals = o.values.filter(isNum);
    if (vals.length < 2) { el.innerHTML = '<p class="empty">Not enough data yet.</p>'; return; }
    const W = el.clientWidth || 640, H = o.height || 200, L = 40, R = 12, T = 12, B = 26;
    let lo = Math.min(...vals, o.band ? o.band.lo : Infinity), hi = Math.max(...vals, o.band ? o.band.hi : -Infinity);
    const pad = (hi - lo) * 0.12 || 1; lo -= pad; hi += pad;
    const n = o.values.length;
    const x = (i) => L + (n === 1 ? 0 : (i / (n - 1)) * (W - L - R));
    const y = (v) => o.invert ? T + ((v - lo) / (hi - lo)) * (H - T - B) : T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    const fmt = o.fmt || ((v) => Math.round(v));
    const xfmt = o.xfmt || ((s) => s);
    let d = "", area = "", started = false, firstX = 0, lastX = 0;
    o.values.forEach((v, i) => {
      if (!isNum(v)) { started = false; return; }
      d += (started ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1);
      if (!area) firstX = x(i);
      area += (area ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1);
      lastX = x(i);
      started = true;
    });
    const baseY = o.invert ? T : H - B;
    const gid = "g" + Math.random().toString(36).slice(2, 8);
    const ticks = niceTicks(lo + pad, hi - pad, 3).map((t) =>
      `<line class="grid-line" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${esc(fmt(t))}</text>`).join("");
    const nx = Math.min(5, n);
    const xt = Array.from({ length: nx }, (_, k) => Math.round((k * (n - 1)) / Math.max(1, nx - 1)))
      .map((i, k) => `<text x="${x(i)}" y="${H - 6}" text-anchor="${k === 0 ? "start" : k === nx - 1 ? "end" : "middle"}">${esc(xfmt(o.labels[i]))}</text>`).join("");
    const band = o.band ? `<rect x="${L}" y="${Math.min(y(o.band.lo), y(o.band.hi))}" width="${W - L - R}" height="${Math.abs(y(o.band.lo) - y(o.band.hi))}" fill="var(--band)" rx="4"/>` : "";
    const lastI = o.values.map(isNum).lastIndexOf(true);
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.label || "Trend")}">
      <defs><linearGradient id="${gid}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${o.color}" stop-opacity="0.28"/><stop offset="1" stop-color="${o.color}" stop-opacity="0"/></linearGradient></defs>
      ${band}${ticks}
      ${o.area !== false ? `<path d="${area}L${lastX} ${baseY}L${firstX} ${baseY}Z" fill="url(#${gid})"/>` : ""}
      <path d="${d}" fill="none" stroke="${o.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      <circle cx="${x(lastI)}" cy="${y(o.values[lastI])}" r="4.5" fill="${o.color}" stroke="var(--card)" stroke-width="2"/>
      ${xt}
      <line class="cross" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>
      <circle class="hov" r="5" fill="${o.color}" stroke="var(--card)" stroke-width="2" visibility="hidden"/>
      <rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent" class="hit"/>
    </svg>`;
    const svg = el.querySelector("svg"), cross = svg.querySelector(".cross"), hov = svg.querySelector(".hov");
    const move = (ev) => {
      const r = svg.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * W;
      let best = -1, bd = Infinity;
      o.values.forEach((v, i) => { if (isNum(v) && Math.abs(x(i) - px) < bd) { bd = Math.abs(x(i) - px); best = i; } });
      if (best < 0) return;
      const cx = x(best), cy = y(o.values[best]);
      cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("visibility", "visible");
      hov.setAttribute("cx", cx); hov.setAttribute("cy", cy); hov.setAttribute("visibility", "visible");
      showTip(r.left + (cx / W) * r.width, r.top + (cy / H) * r.height,
        `<b>${esc(fmt(o.values[best]))}</b> ${esc(o.unit || "")}<br>${esc((o.tipfmt || xfmt)(o.labels[best]))}`);
    };
    const leave = () => { cross.setAttribute("visibility", "hidden"); hov.setAttribute("visibility", "hidden"); hideTip(); };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointerleave", leave);
  }

  /* opts: labels[], values[], color, fmt, xfmt, tipfmt, height, accentLast */
  function bars(el, o) {
    if (!o.values.some((v) => isNum(v) && v > 0)) { el.innerHTML = '<p class="empty">No data in this range yet.</p>'; return; }
    const W = el.clientWidth || 640, H = o.height || 200, L = 40, R = 8, T = 12, B = 26;
    const hi = Math.max(...o.values.filter(isNum)) * 1.1 || 1;
    const n = o.values.length, slot = (W - L - R) / n, bw = Math.max(3, Math.min(28, slot - 2));
    const y = (v) => T + (1 - v / hi) * (H - T - B);
    const fmt = o.fmt || ((v) => Math.round(v)), xfmt = o.xfmt || ((s) => s);
    const ticks = niceTicks(0, hi / 1.1, 3).map((t) =>
      `<line class="grid-line" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${esc(fmt(t))}</text>`).join("");
    let rects = "";
    o.values.forEach((v, i) => {
      if (!isNum(v) || v <= 0) return;
      const x0 = L + i * slot + (slot - bw) / 2, h = Math.max(2, y(0) - y(v)), r = Math.min(4, bw / 2);
      const c = o.accentLast && i === n - 1 ? o.accentLast : o.color;
      // rounded data-end, square baseline
      rects += `<path data-i="${i}" d="M${x0} ${y(0)}V${y(0) - h + r}Q${x0} ${y(0) - h} ${x0 + r} ${y(0) - h}H${x0 + bw - r}Q${x0 + bw} ${y(0) - h} ${x0 + bw} ${y(0) - h + r}V${y(0)}Z" fill="${c}"/>`;
    });
    const every = Math.ceil(n / 6);
    const xt = o.labels.map((l, i) => (i % every === 0 || i === n - 1) && (i === n - 1 || n - 1 - i >= every / 2)
      ? `<text x="${L + i * slot + slot / 2}" y="${H - 6}" text-anchor="middle">${esc(xfmt(l))}</text>` : "").join("");
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.label || "Bars")}">${ticks}${rects}${xt}
      <rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent"/></svg>`;
    const svg = el.querySelector("svg");
    const move = (ev) => {
      const r = svg.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * W;
      const i = Math.floor((px - L) / slot);
      if (i < 0 || i >= n) return hideTip();
      svg.querySelectorAll("path[data-i]").forEach((p) => p.setAttribute("opacity", p.dataset.i == i ? 1 : 0.55));
      const v = o.values[i] || 0;
      showTip(r.left + ((L + i * slot + slot / 2) / W) * r.width, r.top + (y(v) / H) * r.height,
        `<b>${esc(fmt(v))}</b> ${esc(o.unit || "")}<br>${esc((o.tipfmt || xfmt)(o.labels[i]))}`);
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointerleave", () => { hideTip(); svg.querySelectorAll("path[data-i]").forEach((p) => p.setAttribute("opacity", 1)); });
  }

  /* opts: labels[], stacks:[{name,color,values[]}], fmt (for totals), xfmt, tipfmt */
  function stacked(el, o) {
    const n = o.labels.length;
    const totals = o.labels.map((_, i) => o.stacks.reduce((a, s) => a + (s.values[i] || 0), 0));
    if (!totals.some((t) => t > 0)) { el.innerHTML = '<p class="empty">No data yet.</p>'; return; }
    const W = el.clientWidth || 640, H = o.height || 210, L = 40, R = 8, T = 12, B = 26;
    const hi = Math.max(...totals, o.min || 0) * 1.05;
    const slot = (W - L - R) / n, bw = Math.max(4, Math.min(26, slot - 4));
    const y = (v) => T + (1 - v / hi) * (H - T - B);
    const fmt = o.fmt || ((v) => Math.round(v)), xfmt = o.xfmt || ((s) => s);
    const ticks = (o.ticks || niceTicks(0, hi, 3)).map((t) =>
      `<line class="grid-line" x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}"/><text x="${L - 8}" y="${y(t) + 4}" text-anchor="end">${esc(fmt(t))}</text>`).join("");
    let rects = "";
    o.labels.forEach((_, i) => {
      let acc = 0;
      const x0 = L + i * slot + (slot - bw) / 2;
      o.stacks.forEach((s, k) => {
        const v = s.values[i] || 0; if (!v) return;
        const top = y(acc + v), h = y(acc) - top;
        const isTop = o.stacks.slice(k + 1).every((t) => !(t.values[i] > 0));
        // 2px surface gap between segments, rounded top only on the last segment
        rects += `<rect data-i="${i}" x="${x0}" y="${top + (acc ? 1 : 0)}" width="${bw}" height="${Math.max(1, h - (acc ? 2 : 0))}" rx="${isTop ? 3 : 0}" fill="${s.color}"/>`;
        acc += v;
      });
    });
    const every = Math.ceil(n / 7);
    const xt = o.labels.map((l, i) => i % every === 0 ? `<text x="${L + i * slot + slot / 2}" y="${H - 6}" text-anchor="middle">${esc(xfmt(l))}</text>` : "").join("");
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.label || "Stacked bars")}">${ticks}${rects}${xt}
      <rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent"/></svg>`;
    const svg = el.querySelector("svg");
    const move = (ev) => {
      const r = svg.getBoundingClientRect(), px = ((ev.clientX - r.left) / r.width) * W;
      const i = Math.floor((px - L) / slot);
      if (i < 0 || i >= n || !totals[i]) return hideTip();
      svg.querySelectorAll("rect[data-i]").forEach((p) => p.setAttribute("opacity", p.dataset.i == i ? 1 : 0.5));
      const parts = o.stacks.filter((s) => s.values[i]).map((s) => `${esc(s.name)} ${esc(fmt(s.values[i]))}`).join(" · ");
      showTip(r.left + ((L + i * slot + slot / 2) / W) * r.width, r.top + (y(totals[i]) / H) * r.height,
        `<b>${esc(fmt(totals[i]))}</b> ${esc((o.tipfmt || xfmt)(o.labels[i]))}<br>${parts}`);
    };
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerdown", move);
    svg.addEventListener("pointerleave", () => { hideTip(); svg.querySelectorAll("rect[data-i]").forEach((p) => p.setAttribute("opacity", 1)); });
  }

  function spark(values, color, { invert = false } = {}) {
    const vals = values.filter(isNum);
    if (vals.length < 2) return "";
    const W = 120, H = 30, lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
    const x = (i) => (i / (values.length - 1)) * W;
    const y = (v) => 3 + (invert ? (v - lo) / span : 1 - (v - lo) / span) * (H - 6);
    let d = "", started = false, li = 0;
    values.forEach((v, i) => { if (!isNum(v)) { started = false; return; } d += (started ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); started = true; li = i; });
    return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><path d="${d}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="${x(li)}" cy="${y(values[li])}" r="2.5" fill="${color}"/></svg>`;
  }

  /* A progress ring: value/max filled, big number in the middle. */
  function ring({ value, max = 100, color, text, unit = "" }) {
    const r = 52, c = 2 * Math.PI * r, f = isNum(value) ? Math.max(0, Math.min(1, value / max)) : 0;
    return `<svg viewBox="0 0 132 132" role="img" aria-label="${esc(text)} ${esc(unit)}">
      <circle class="track" cx="66" cy="66" r="${r}" fill="none" stroke-width="11"/>
      <circle cx="66" cy="66" r="${r}" fill="none" stroke="${color}" stroke-width="11" stroke-linecap="round"
        stroke-dasharray="${(f * c).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 66 66)"/>
      <text class="val${String(text).length > 4 ? " long" : ""}" x="66" y="${unit ? 68 : 75}" text-anchor="middle">${esc(text)}</text>
      ${unit ? `<text class="unit" x="66" y="88" text-anchor="middle">${esc(unit)}</text>` : ""}
    </svg>`;
  }

  window.Charts = { line, bars, stacked, spark, ring, hideTip };
})();
