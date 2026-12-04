/* Daily Health dashboard: fetch encrypted data, decrypt with the passphrase in the browser, render. */
(() => {
  const KEY = "zepp-daily-passphrase";
  const $ = (id) => document.getElementById(id);
  const store = {
    get() { try { return localStorage.getItem(KEY); } catch { return null; } },
    set(v) { try { localStorage.setItem(KEY, v); } catch { /* private mode */ } },
    clear() { try { localStorage.removeItem(KEY); } catch { /* ignore */ } },
  };

  const b64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

  async function decrypt(envelope, passphrase) {
    const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(passphrase), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey(
      { name: "PBKDF2", hash: "SHA-256", salt: b64(envelope.salt), iterations: envelope.iter },
      base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(envelope.iv) }, key, b64(envelope.ct));
    return JSON.parse(new TextDecoder().decode(plain));
  }

  async function fetchEnvelope() {
    const url = (window.ZEPP_DATA_URL || "data.enc") + "?t=" + Date.now();
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) throw new Error("Could not download data (HTTP " + res.status + ")");
    return res.json();
  }

  function showLock(msg) {
    $("dash").hidden = true;
    $("lock").hidden = false;
    $("lock-error").hidden = !msg;
    $("lock-error").textContent = msg || "";
  }

  async function load(passphrase) {
    let env;
    try { env = await fetchEnvelope(); } catch (e) { return showLock(e.message + ". Check your connection."); }
    let data;
    try { data = await decrypt(env, passphrase); } catch { store.clear(); return showLock("That passphrase did not unlock the data."); }
    store.set(passphrase);
    render(data);
  }

  // ---------- formatting ----------
  const num = (v) => (v === null || v === undefined || v === "" || isNaN(Number(v)) ? undefined : Number(v));
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmtDate = (iso) => new Date(iso + "T12:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" });
  const hm = (min) => `${Math.floor(min / 60)}h ${String(Math.round(min % 60)).padStart(2, "0")}m`;
  const lastDays = (n, endIso) => {
    const out = [], end = new Date(endIso + "T12:00:00");
    for (let i = n - 1; i >= 0; i--) { const d = new Date(end); d.setDate(d.getDate() - i); out.push(d.toISOString().slice(0, 10)); }
    return out;
  };

  function render(data) {
    $("lock").hidden = true;
    $("dash").hidden = false;
    const s = data.summary || {};
    const updated = new Date(data.updated);
    $("updated").textContent = "Updated " + updated.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    const ageH = (Date.now() - updated.getTime()) / 36e5;
    $("stale").hidden = ageH < 36;
    $("stale").textContent = `This data is ${Math.round(ageH)} hours old. The daily job may have failed; check the Actions tab on GitHub.`;

    $("hero").className = "card hero " + (s.level || "unknown");
    $("hero-date").textContent = s.date ? fmtDate(s.date) : "";
    $("headline").textContent = s.headline || "";
    $("advice").textContent = s.advice || "";

    $("metrics").innerHTML = (s.metrics || []).map(tile).join("");

    const end = s.date || new Date().toISOString().slice(0, 10);
    const days = data.days || {};
    $("chart-hrv").innerHTML = lineChart(lastDays(30, end).map((d) => [d, num(days[d]?.hrv_ms ?? days[d]?.hrv_sdnn_ms)]), { band: true, unit: "ms" });
    $("chart-rhr").innerHTML = lineChart(lastDays(30, end).map((d) => [d, num(days[d]?.rhr)]), { unit: "bpm" });
    $("chart-sleep").innerHTML = sleepChart(lastDays(14, end).map((d) => [d, days[d]?.sleep]));

    const since = lastDays(14, end)[0];
    const ws = (data.workouts || []).filter((w) => w.date >= since);
    $("workouts").innerHTML = ws.length ? ws.map(workoutRow).join("") : '<li class="muted">No workouts in the last 14 days.</li>';

    const st = data.status || {};
    $("sources").textContent = `Zepp: ${st.zepp || "?"} · Strava: ${st.strava || "?"}`;
    coachText = data.coach_md || "";
    window.Coach?.onData(data);
    $("copy-coach").disabled = !coachText;
    scheduleReminder();
  }

  let coachText = "";
  async function copyCoach() {
    try { await navigator.clipboard.writeText(coachText); }
    catch {
      const t = document.createElement("textarea"); t.value = coachText; document.body.appendChild(t);
      t.select(); document.execCommand("copy"); t.remove();
    }
    $("copy-ok").hidden = false; setTimeout(() => { $("copy-ok").hidden = true; }, 2500);
  }

  function tile(m) {
    let note = "";
    if (m.key === "hrv" && m.baseline) note = `${m.delta_pct >= 0 ? "+" : ""}${m.delta_pct}% vs ${m.baseline} ms normal`;
    else if (m.key === "rhr" && m.baseline) note = `${m.delta >= 0 ? "+" : ""}${m.delta} vs ${m.baseline} bpm normal`;
    else if (m.key === "sleep") note = [m.score ? `score ${m.score}` : "", m.deep_rem_pct != null ? `${m.deep_rem_pct}% deep+REM` : "", m.debt_week ? `week debt ${m.debt_week}` : ""].filter(Boolean).join(" · ");
    else if (m.key === "load") note = `usual ${m.baseline}` + (m.ratio ? ` · ratio ${m.ratio}` : "");
    else if (m.status && m.status !== "normal") note = m.status;
    const val = typeof m.value === "number" ? m.value.toLocaleString() : esc(m.value);
    return `<div class="tile ${esc(m.status)}"><div class="label">${esc(m.label)}</div>
      <div class="value">${val}<span class="unit">${esc(m.unit || "")}</span></div>
      <div class="note">${esc(note)}</div></div>`;
  }

  function workoutRow(w) {
    const bits = [];
    if (w.duration_s) bits.push(hm(w.duration_s / 60));
    if (w.distance_m) bits.push((w.distance_m / 1000).toFixed(2) + " km");
    if (w.avg_hr) bits.push(Math.round(w.avg_hr) + " bpm avg");
    const name = w.name ? `${esc(w.type)} · ${esc(w.name)}` : esc(w.type);
    const title = w.url ? `<a href="${esc(w.url)}" target="_blank" rel="noopener">${name}</a>` : name;
    return `<li><div><div>${title}</div><div class="muted small">${esc(fmtDate(w.date))}</div></div><div class="small">${esc(bits.join(" · "))}</div></li>`;
  }

  // ---------- charts (plain SVG) ----------
  function lineChart(points, { band = false, unit = "" } = {}) {
    const vals = points.map((p) => p[1]).filter((v) => typeof v === "number");
    if (vals.length < 2) return '<p class="muted small">Not enough data yet.</p>';
    const W = 360, H = 150, L = 30, R = 8, T = 10, B = 22;
    const mean = vals.reduce((a, b) => a + b, 0) / vals.length;
    const sd = Math.sqrt(vals.reduce((a, b) => a + (b - mean) ** 2, 0) / vals.length);
    let lo = Math.min(...vals, band ? mean - sd : Infinity), hi = Math.max(...vals, band ? mean + sd : -Infinity);
    const pad = (hi - lo) * 0.15 || 2; lo -= pad; hi += pad;
    const x = (i) => L + (i / (points.length - 1)) * (W - L - R);
    const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    let path = "", dots = "";
    points.forEach(([, v], i) => {
      if (typeof v !== "number") return;
      path += (path ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1);
      dots += `<circle cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="2.5" fill="var(--accent)"/>`;
    });
    const bandRect = band ? `<rect x="${L}" y="${y(mean + sd)}" width="${W - L - R}" height="${y(mean - sd) - y(mean + sd)}" fill="var(--band)"/>` : "";
    const ticks = [lo + pad, (lo + hi) / 2, hi - pad].map((v) => `<text x="${L - 6}" y="${y(v) + 3}" text-anchor="end">${Math.round(v)}</text><line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/>`).join("");
    const first = points[0][0].slice(5), last = points[points.length - 1][0].slice(5);
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Trend in ${unit}">${bandRect}${ticks}
      <path d="${path}" fill="none" stroke="var(--accent)" stroke-width="2"/>${dots}
      <text x="${L}" y="${H - 6}">${first}</text><text x="${W - R}" y="${H - 6}" text-anchor="end">${last}</text></svg>`;
  }

  function sleepChart(points) {
    const W = 360, H = 160, L = 30, R = 8, T = 10, B = 22;
    const maxMin = Math.max(540, ...points.map(([, s]) => s ? (s.asleep_min + (s.awake_min || 0)) : 0));
    const bw = (W - L - R) / points.length;
    const y = (m) => T + (1 - m / maxMin) * (H - T - B);
    let bars = "";
    points.forEach(([d, s], i) => {
      const x0 = L + i * bw + bw * 0.15, w = bw * 0.7;
      if (s) {
        let acc = 0;
        for (const [k, c] of [["deep_min", "var(--deep)"], ["rem_min", "var(--rem)"], ["light_min", "var(--light)"], ["awake_min", "var(--awake)"]]) {
          const m = s[k] || 0; if (!m) continue;
          bars += `<rect x="${x0.toFixed(1)}" y="${y(acc + m).toFixed(1)}" width="${w.toFixed(1)}" height="${(y(acc) - y(acc + m)).toFixed(1)}" fill="${c}"><title>${d}: ${hm(s.asleep_min)} asleep</title></rect>`;
          acc += m;
        }
      }
      if (i % 2 === 0) bars += `<text x="${(x0 + w / 2).toFixed(1)}" y="${H - 6}" text-anchor="middle">${d.slice(8)}</text>`;
    });
    const grid = [240, 360, 480].map((m) => `<line x1="${L}" x2="${W - R}" y1="${y(m)}" y2="${y(m)}" stroke="var(--line)"/><text x="${L - 6}" y="${y(m) + 3}" text-anchor="end">${m / 60}h</text>`).join("");
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Sleep stages per night">${grid}${bars}</svg>`;
  }

  // ---------- Android app: daily reminder notification ----------
  async function scheduleReminder() {
    const LN = window.Capacitor?.Plugins?.LocalNotifications;
    if (!LN) return;
    try {
      const perm = await LN.requestPermissions();
      if (perm.display !== "granted") return;
      await LN.cancel({ notifications: [{ id: 1 }] });
      await LN.schedule({ notifications: [{
        id: 1, title: "Your daily health summary is ready",
        body: "Tap to see sleep, HRV and today's training advice.",
        schedule: { on: { hour: window.ZEPP_REMINDER_HOUR ?? 8, minute: window.ZEPP_REMINDER_MINUTE ?? 30 }, allowWhileIdle: true },
      }] });
    } catch (e) { console.warn("reminder", e); }
  }

  // ---------- wiring ----------
  $("unlock").addEventListener("submit", (e) => { e.preventDefault(); load($("pass").value); });
  $("refresh").addEventListener("click", () => { const p = store.get(); p ? load(p) : showLock(); });
  $("copy-coach").addEventListener("click", copyCoach);
  $("forget").addEventListener("click", () => { store.clear(); showLock(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && store.get()) load(store.get()); });
  window.Coach?.init();
  const saved = store.get();
  saved ? load(saved) : showLock();
})();
