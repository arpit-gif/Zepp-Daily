/* Daily Health dashboard: fetch encrypted data, decrypt with the passphrase in the browser, render. */
(() => {
  const KEY = "zepp-daily-passphrase";
  const $ = (id) => document.getElementById(id);
  const ls = {
    get(k, d = null) { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
    del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
  };
  const store = { get: () => ls.get(KEY), set: (v) => ls.set(KEY, v), clear: () => ls.del(KEY) };
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  // ---------- GitHub (Refresh now, and plan sync in coach.js) ----------
  const GH = {
    repo() {
      if (window.ZEPP_REPO) return window.ZEPP_REPO;
      const m = location.hostname.match(/^([^.]+)\.github\.io$/);
      const name = location.pathname.split("/").filter(Boolean)[0];
      return m && name ? `${m[1]}/${name}` : "";
    },
    token: () => (ls.get("coach-github-token") || "").trim(),
    async api(path, opts = {}) {
      return fetch(`https://api.github.com/repos/${GH.repo()}${path}`, {
        ...opts, cache: "no-store",
        headers: { authorization: `Bearer ${GH.token()}`, accept: "application/vnd.github+json", ...(opts.headers || {}) },
      });
    },
  };
  window.GH = GH;

  // ---------- data ----------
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
    const res = await fetch((window.ZEPP_DATA_URL || "data.enc") + "?t=" + Date.now(), { cache: "no-store" });
    if (!res.ok) throw new Error("Could not download data (HTTP " + res.status + ")");
    return res.json();
  }
  function showLock(msg) {
    $("dash").hidden = true; $("lock").hidden = false;
    $("lock-error").hidden = !msg; $("lock-error").textContent = msg || "";
  }
  let DATA = null;
  async function load(passphrase) {
    let env;
    try { env = await fetchEnvelope(); } catch (e) { return showLock(e.message + ". Check your connection."); }
    try { DATA = await decrypt(env, passphrase); } catch { store.clear(); return showLock("That passphrase did not unlock the data."); }
    store.set(passphrase);
    render();
  }

  // ---------- formatting ----------
  const num = (v) => (v === null || v === undefined || v === "" || isNaN(Number(v)) ? undefined : Number(v));
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const D = (iso) => new Date(iso.slice(0, 10) + "T12:00:00");
  const fmtDay = (iso) => D(iso).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  const fmtShort = (iso) => D(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  const fmtMonth = (ym) => new Date(ym + "-15T12:00:00").toLocaleDateString(undefined, { month: "short", year: "2-digit" });
  const hm = (min) => `${Math.floor(min / 60)}h ${String(Math.round(min % 60)).padStart(2, "0")}m`;
  const clock = (s) => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60; return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };
  const pace = (sPerKm) => num(sPerKm) ? `${Math.floor(sPerKm / 60)}:${String(Math.round(sPerKm % 60)).padStart(2, "0")}` : "–";
  const km = (m) => (m / 1000).toFixed(m >= 100000 ? 0 : m >= 10000 ? 1 : 2);
  const isoDay = (d) => d.toLocaleDateString("en-CA");
  const addDays = (iso, n) => { const d = D(iso); d.setDate(d.getDate() + n); return isoDay(d); };
  const range = (endIso, n) => Array.from({ length: n }, (_, i) => addDays(endIso, i - n + 1));
  const mondayOf = (iso) => { const d = D(iso); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return isoDay(d); };

  const extras = () => { try { return JSON.parse(ls.get("coach-extras", "{}")) || {}; } catch { return {}; } };
  const sportName = (w) => extras().sport_names?.[w.sport_code] || w.type;
  const exName = (code) => (code === undefined || code === null || code === "") ? "" : (typeof code === "string" && isNaN(Number(code)) ? code : extras().exercise_names?.[code] || DATA?.plan?.exercise_names?.[code] || `Exercise ${code}`);

  const KIND = (w) => {
    const t = (w.type || "").toLowerCase();
    if (/run|treadmill/.test(t)) return "run";
    if (/ride|cycl/.test(t)) return "ride";
    if (/walk|hike/.test(t)) return "walk";
    if (/strength|weight/.test(t) || w.sets || w.detail?.sets) return "strength";
    if (/swim/.test(t)) return "swim";
    return "other";
  };
  const ICON = {
    run: '<path d="M13 4a2 2 0 1 0 0 .01M7 21l3-6 3 2v4M10 15l1-5-3 1-2 3M11 10l3 2 3-1" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
    ride: '<circle cx="6" cy="16" r="3.5" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="18" cy="16" r="3.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M6 16l4-7h5l3 7M10 9l2 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>',
    walk: '<path d="M12 4a1.6 1.6 0 1 0 0 .01M10 21l1.5-6L14 17v4M11.5 15l.5-5-3 2v3M12 10l2.5 2.5L17 13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
    strength: '<path d="M3 10v4M6 7v10M18 7v10M21 10v4M6 12h12" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>',
    swim: '<path d="M3 17c2 1.5 4 1.5 6 0s4-1.5 6 0 4 1.5 6 0M3 13c2 1.5 4 1.5 6 0s4-1.5 6 0 4 1.5 6 0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    other: '<path d="M3 12h4l3-7 4 14 3-7h4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
  };
  const ACCENT = { run: "--c-strain", ride: "--c-hr", walk: "--c-recovery", strength: "--c-sleep", swim: "--c-hrv", other: "--c-coach" };

  // ---------- render ----------
  function render() {
    const data = DATA;
    $("lock").hidden = true; $("dash").hidden = false;
    const s = data.summary || {};
    const updated = new Date(data.updated);
    $("hero-date").textContent = (s.date ? D(s.date).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) : "") + " · " + updated.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    const ageH = (Date.now() - updated.getTime()) / 36e5;
    $("stale").hidden = ageH < 36;
    $("stale").textContent = `This data is ${Math.round(ageH)} hours old. The daily job may have failed; check the Actions tab on GitHub.`;

    renderToday(data);
    renderActivity(data);
    renderTrends(data);
    const st = data.status || {};
    $("sources").textContent = Object.entries(st).map(([k, v]) => `${k}: ${v}`).join(" · ");
    coachText = data.coach_md || "";
    $("copy-coach").disabled = !coachText;
    window.Coach?.onData(data);
    scheduleReminder();
  }

  const metric = (s, key) => (s.metrics || []).find((m) => m.key === key) || {};

  function renderToday(data) {
    const s = data.summary || {};
    const end = s.date || isoDay(new Date());
    const days = data.days || {};
    const rd = metric(s, "readiness"), sl = metric(s, "sleep"), ld = metric(s, "load");
    const sleepPct = sl.score ? num(sl.score) : sl.minutes ? Math.round((sl.minutes / 450) * 100) : undefined;
    const ratio = num(ld.ratio);
    $("rings").innerHTML = [
      { label: "Recovery", color: css("--c-recovery"), value: num(rd.value), text: num(rd.value) ?? "–", unit: "readiness", sub: rd.status || levelWord(s.level) },
      { label: "Sleep", color: css("--c-sleep"), value: sleepPct, text: sl.value || "–", unit: sl.score ? `score ${sl.score}` : "asleep", sub: sl.week_avg ? `avg ${sl.week_avg}` : "" },
      { label: "Load", color: css("--c-strain"), value: ratio !== undefined ? ratio * 66.7 : undefined, text: ratio !== undefined ? ratio.toFixed(1) + "×" : "–", unit: "vs usual", sub: ld.value ? `${ld.value} in 7 days` : "" },
    ].map((r) => `<div class="ring">${Charts.ring({ value: r.value, max: 100, color: r.color, text: String(r.text), unit: r.unit })}
        <div class="label">${esc(r.label)}</div><div class="sub">${esc(r.sub || "")}</div></div>`).join("");

    const chip = $("level-chip");
    chip.className = "chip " + (s.level || "unknown");
    chip.innerHTML = `<span>${esc({ good: "Green light", caution: "Caution", rest: "Recover", unknown: "No data" }[s.level] || "Today")}</span>`;
    $("headline").textContent = s.headline || "";
    $("advice").textContent = s.advice || "";

    // latest workout + feedback
    const latest = [...(data.workouts || [])].sort((a, b) => (b.start || "").localeCompare(a.start || ""))[0];
    $("latest-card").hidden = !latest;
    if (latest) {
      $("latest").innerHTML = workoutRow(latest, true) + (latest.feedback ? `<div class="note-body feedback">${mdLite(latest.feedback.text)}</div>` : "");
      $("latest-open").onclick = () => openWorkout(latest.id);
      $("latest").querySelector(".workout").onclick = () => openWorkout(latest.id);
    }

    const r14 = range(end, 14);
    const series = (f) => r14.map((d) => num(days[d] && f(days[d])));
    const tiles = [
      { k: "hrv", c: "--c-hrv", label: "HRV", f: (r) => r.hrv_ms ?? r.hrv_sdnn_ms },
      { k: "rhr", c: "--c-hr", label: "Resting HR", f: (r) => r.rhr, invert: true },
      { k: "sleep", c: "--c-sleep", label: "Sleep", f: (r) => r.sleep?.asleep_min },
      { k: "stress", c: "--c-coach", label: "Stress", f: (r) => r.stress?.avg, invert: true },
      { k: "spo2", c: "--c-hr", label: "SpO2", f: (r) => r.spo2 },
      { k: "steps", c: "--c-recovery", label: "Steps yesterday", f: (r) => r.steps },
    ];
    $("metrics").innerHTML = tiles.map((t) => {
      const m = metric(s, t.k);
      if (m.value === undefined) return "";
      let note = "";
      if (t.k === "hrv" && m.baseline) note = `${m.delta_pct >= 0 ? "+" : ""}${m.delta_pct}% vs ${m.baseline} ms normal`;
      else if (t.k === "rhr" && m.baseline) note = `${m.delta >= 0 ? "+" : ""}${m.delta} vs ${m.baseline} normal`;
      else if (t.k === "sleep") note = [m.deep_rem_pct != null ? `${m.deep_rem_pct}% deep+REM` : "", m.debt_week ? `debt ${m.debt_week}` : ""].filter(Boolean).join(" · ");
      else if (m.status && m.status !== "normal") note = m.status;
      const val = typeof m.value === "number" ? m.value.toLocaleString() : esc(m.value);
      return tile(t.label, t.c, val, m.unit || "", note, m.status, Charts.spark(series(t.f), css(t.c), { invert: t.invert }));
    }).join("");

    // fitness tiles
    const runs = (data.workouts || []).filter((w) => KIND(w) === "run");
    const vo2Pts = runs.filter((w) => num(w.vo2_max)).sort((a, b) => a.date.localeCompare(b.date));
    const months = data.months || {};
    const vo2 = vo2Pts.at(-1)?.vo2_max ?? Object.values(months).map((m) => m.vo2_max).filter(num).at(-1);
    const ltDays = Object.keys(days).sort().filter((d) => days[d].lactate_threshold);
    const lt = ltDays.length ? days[ltDays.at(-1)].lactate_threshold : null;
    const wk = (data.weeks || {})[mondayOf(end)] || {};
    const weekVals = Object.entries(data.weeks || {}).slice(-8).map(([, v]) => (v.run_m || 0) / 1000);
    $("fitness").innerHTML = [
      vo2 ? tile("VO2 max", "--c-strain", vo2, "ml/kg/min", vo2Pts.at(-1) ? "from " + fmtShort(vo2Pts.at(-1).date) : "", "", Charts.spark(vo2Pts.slice(-10).map((w) => num(w.vo2_max)), css("--c-strain"))) : "",
      lt?.pace_s_km ? tile("Threshold pace", "--c-hrv", pace(lt.pace_s_km), "/km", "from " + fmtShort(ltDays.at(-1)), "", Charts.spark(ltDays.slice(-10).map((d) => num(days[d].lactate_threshold.pace_s_km)), css("--c-hrv"), { invert: true })) : "",
      lt?.hr ? tile("Threshold HR", "--c-hr", lt.hr, "bpm", "lactate threshold", "", Charts.spark(ltDays.slice(-10).map((d) => num(days[d].lactate_threshold.hr)), css("--c-hr"))) : "",
      tile("This week", "--c-strain", km(wk.run_m || 0), "km", `${wk.runs || 0} runs · ${wk.workouts || 0} workouts`, "", Charts.spark(weekVals, css("--c-strain"))),
    ].join("") || '<p class="empty">VO2 max and lactate threshold appear after your watch estimates them from an outdoor run.</p>';
  }

  function tile(label, color, value, unit, note, status, spark) {
    return `<div class="tile"><div class="label"><i style="background:var(${color})"></i>${esc(label)}</div>
      <div class="value">${value}<span class="unit">${esc(unit)}</span></div>
      <div class="note ${status === "low" || status === "high" ? "status " + status : ""}">${esc(note)}</div>
      <div class="spark">${spark || ""}</div></div>`;
  }
  const levelWord = (l) => ({ good: "Good to train", caution: "Go easy", rest: "Recovery day", unknown: "Waiting for data" }[l] || "Today");

  // ---------- activity ----------
  function workoutRow(w, compact = false) {
    const k = KIND(w), dist = num(w.distance_m), dur = num(w.duration_s);
    const main = dist > 200 ? `${km(dist)} km` : dur ? clock(dur) : "";
    const sub = k === "run" && num(w.avg_pace_s_km) ? `${pace(w.avg_pace_s_km)} /km` : k === "strength" && (w.detail?.sets || w.sets) ? `${(w.detail?.sets || w.sets).length} sets` : num(w.avg_hr) ? `${Math.round(w.avg_hr)} bpm` : dur && dist > 200 ? clock(dur) : "";
    const when = new Date(w.start || w.date).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
    return `<button class="workout" data-id="${esc(w.id)}" style="--accent:var(${ACCENT[k]})">
      <span class="ic"><svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg></span>
      <span><span class="t">${esc(w.name || sportName(w))}</span><br><span class="s">${esc(when)}${w.feedback && !compact ? " · coach feedback" : ""}</span></span>
      <span class="m">${esc(main)}<small>${esc(sub)}</small></span></button>`;
  }

  function renderActivity(data) {
    const ws = [...(data.workouts || [])].sort((a, b) => (b.start || "").localeCompare(a.start || ""));
    if (!ws.length) { $("activity-list").innerHTML = '<p class="empty">No workouts yet.</p>'; return; }
    const groups = new Map();
    ws.forEach((w) => { const m = mondayOf(w.date); if (!groups.has(m)) groups.set(m, []); groups.get(m).push(w); });
    let html = "";
    for (const [m, list] of groups) {
      const runM = list.filter((w) => KIND(w) === "run").reduce((a, w) => a + (num(w.distance_m) || 0), 0);
      const t = list.reduce((a, w) => a + (num(w.duration_s) || 0), 0);
      html += `<div class="week"><h3>Week of ${esc(fmtShort(m))}</h3><span>${runM ? km(runM) + " km run · " : ""}${hm(t / 60)}</span></div>` + list.map((w) => workoutRow(w)).join("");
    }
    $("activity-list").innerHTML = html;
    $("activity-list").querySelectorAll(".workout").forEach((b) => b.addEventListener("click", () => openWorkout(b.dataset.id)));
  }

  // ---------- workout detail ----------
  let map = null;
  function openWorkout(id) {
    const w = (DATA.workouts || []).find((x) => x.id === id);
    if (!w) return;
    const k = KIND(w), det = w.detail || {};
    $("d-title").textContent = w.name || sportName(w);
    $("d-date").textContent = new Date(w.start || w.date).toLocaleString(undefined, { weekday: "long", day: "numeric", month: "long", hour: "numeric", minute: "2-digit" });
    const stats = [];
    const add = (label, v, unit = "") => { if (v !== undefined && v !== null && v !== "" && v !== "–") stats.push(`<div><div class="k">${esc(label)}</div><div class="v">${esc(v)}<small>${esc(unit)}</small></div></div>`); };
    if (num(w.distance_m) > 200) add("Distance", km(w.distance_m), "km");
    if (num(w.duration_s)) add("Time", clock(w.duration_s));
    if (k === "run" || k === "walk") add("Avg pace", pace(w.avg_pace_s_km), "/km");
    if (k === "ride" && num(w.distance_m) && num(w.duration_s)) add("Avg speed", ((w.distance_m / w.duration_s) * 3.6).toFixed(1), "km/h");
    add("Avg HR", num(w.avg_hr) && Math.round(w.avg_hr), "bpm");
    add("Max HR", num(w.max_hr) && Math.round(w.max_hr), "bpm");
    add("Cadence", num(w.avg_cadence) && Math.round(w.avg_cadence), "spm");
    add("Elevation", num(w.elevation_gain_m) && Math.round(w.elevation_gain_m), "m");
    add("Calories", num(w.calories) && Math.round(w.calories), "kcal");
    add("Aerobic TE", w.training_effect);
    add("Anaerobic TE", w.anaerobic_te);
    add("Load", w.training_load);
    add("VO2 max", w.vo2_max);
    let html = `<div class="stats">${stats.join("")}</div>`;
    if (w.feedback) html += `<article class="card"><h3><span class="dot coach"></span>Coach feedback</h3><div class="note-body">${mdLite(w.feedback.text)}</div></article>`;
    if (det.route) html += `<div id="d-map" class="map" role="img" aria-label="Route map"></div>`;
    if (det.splits?.length) html += splitsTable(det.splits, num(w.distance_m));
    if (det.hr) html += `<article class="card"><h3>Heart rate</h3><div id="d-hr" class="chart"></div></article>`;
    const paceSeries = paceFromDist(det.dist);
    if (paceSeries && (k === "run" || k === "walk")) html += `<article class="card"><h3>Pace</h3><p class="muted small">Minutes per km, averaged per minute. Up is faster.</p><div id="d-pace" class="chart"></div></article>`;
    const sets = det.sets || w.sets;
    if (sets?.length) html += setsTable(w, sets);
    if (!det.splits && !det.hr && !sets && w.source === "zepp") html += `<p class="empty">Detailed data (splits, heart rate, route) is added by the next update for workouts from the last 90 days.</p>`;
    html += `<div class="row-btns" style="margin-top:12px">
      <button class="ghost" id="d-ask">Ask the coach about this workout</button>
      ${w.url ? `<a class="small" href="${esc(w.url)}" target="_blank" rel="noopener">Open in Strava</a>` : ""}
      ${w.sport_code !== undefined && !/^(Run|Treadmill|Walk|Ride|Indoor ride|Strength)$/.test(w.type) ? `<button class="ghost small" id="d-rename">Name this sport</button>` : ""}
    </div>`;
    $("d-body").innerHTML = html;
    $("detail").hidden = false; document.body.style.overflow = "hidden";
    $("detail").scrollTop = 0;

    if (det.hr) Charts.line($("d-hr"), { labels: det.hr.map((p) => p[0]), values: det.hr.map((p) => p[1]), color: css("--c-bad"), unit: "bpm", xfmt: (t) => clock(t), label: "Heart rate during the workout", height: 180 });
    if (paceSeries && $("d-pace")) Charts.line($("d-pace"), { labels: paceSeries.map((p) => p[0]), values: paceSeries.map((p) => p[1]), color: css("--c-hr"), unit: "/km", invert: true, fmt: (v) => pace(v), xfmt: (t) => clock(t), label: "Pace during the workout", height: 180 });
    if (det.route) drawMap(det.route);
    $("d-ask").onclick = () => { closeWorkout(); switchTab("coach"); window.Coach?.prefill(`About my ${(w.name || sportName(w)).toLowerCase()} on ${fmtShort(w.date)}: `); };
    const rn = $("d-rename");
    if (rn) rn.onclick = async () => {
      const name = prompt("What sport is this?", sportName(w));
      if (!name) return;
      await window.Coach?.saveExtras((x) => { x.sport_names = { ...(x.sport_names || {}), [w.sport_code]: name.trim() }; });
      render(); openWorkout(id);
    };
    const save = $("sets-save");
    if (save) save.onclick = async () => {
      const rows = [...$("d-body").querySelectorAll("tr[data-set]")];
      const edits = rows.map((r) => ({ kg: r.querySelector("input.kg").value.trim(), exercise: r.querySelector("input.name").value.trim() }));
      $("sets-msg").textContent = "Saving...";
      const msg = await window.Coach?.saveExtras((x) => {
        x.set_edits = { ...(x.set_edits || {}), [w.id]: edits };
        sets.forEach((s, i) => { if (edits[i].exercise && num(s.exercise) !== undefined) x.exercise_names = { ...(x.exercise_names || {}), [s.exercise]: edits[i].exercise }; });
      });
      sets.forEach((s, i) => { if (edits[i].kg) s.kg = Number(edits[i].kg); });
      $("sets-msg").textContent = msg || "Saved";
    };
  }
  function closeWorkout() { $("detail").hidden = true; document.body.style.overflow = ""; Charts.hideTip(); if (map) { map.remove(); map = null; } }

  function splitsTable(splits, dist) {
    // Rows past the whole kilometres are a partial km: show its real pace and leave it out of "fastest".
    const whole = dist ? Math.floor(dist / 1000) : splits.length;
    splits = splits.map((s, i) => i < whole || !dist ? s : { ...s, part: (dist - whole * 1000) / 1000 })
      .map((s) => s.part ? { ...s, s: s.part > 0.05 ? s.s / s.part : s.s } : s);
    const full = splits.filter((s) => s.s && !s.part);
    const fastest = Math.min(...full.map((s) => s.s)), slowest = Math.max(...full.map((s) => s.s));
    const rows = splits.map((s) => {
      const w = 35 + 65 * ((slowest - s.s) / ((slowest - fastest) || 1));
      return `<tr><td>${s.part ? s.part.toFixed(2) : s.km}</td><td class="num">${pace(s.s)}</td><td style="width:45%"><div class="bar ${s.s === fastest && !s.part ? "fast" : ""}" style="width:${w.toFixed(0)}%"></div></td><td class="num">${s.hr ? s.hr + " bpm" : "–"}</td></tr>`;
    }).join("");
    return `<article class="card"><h3>Splits</h3><p class="muted small">Pace per km. Longer bar is faster; green is your fastest km.</p>
      <table class="splits"><thead><tr><th>Km</th><th class="num">Pace</th><th></th><th class="num">HR</th></tr></thead><tbody>${rows}</tbody></table></article>`;
  }

  function setsTable(w, sets) {
    const edits = extras().set_edits?.[w.id] || [];
    const rows = sets.map((s, i) => `<tr data-set="${i}"><td>${i + 1}</td>
      <td><input class="name" value="${esc(edits[i]?.exercise || exName(s.exercise))}" placeholder="Exercise" aria-label="Exercise for set ${i + 1}"></td>
      <td class="num">${s.reps ?? "–"}</td>
      <td class="num"><input class="kg" inputmode="decimal" value="${esc(edits[i]?.kg || s.kg || "")}" placeholder="kg" aria-label="Weight for set ${i + 1}"></td>
      <td class="num">${s.hr ? s.hr : "–"}</td></tr>`).join("");
    return `<article class="card"><h3>Sets</h3><p class="muted small">Reps come from your watch. Add the weight and exercise name; names are remembered for next time.</p>
      <table class="splits"><thead><tr><th>#</th><th>Exercise</th><th class="num">Reps</th><th class="num">Weight</th><th class="num">HR</th></tr></thead><tbody>${rows}</tbody></table>
      <div class="row-btns" style="margin-top:10px"><button class="primary small" id="sets-save">Save sets</button><span id="sets-msg" class="muted small"></span></div></article>`;
  }

  function paceFromDist(dist) {
    if (!dist || dist.length < 4) return null;
    const out = [];
    for (let i = 2; i < dist.length; i++) {
      const [t1, d1] = dist[i], [t0, d0] = dist[i - 2];
      const dd = d1 - d0, dt = t1 - t0;
      if (dd > 20 && dt > 0) { const p = (dt / dd) * 1000; if (p > 150 && p < 1200) out.push([t1, Math.round(p)]); }
    }
    return out.length > 3 ? out : null;
  }

  function drawMap(route) {
    if (!window.L) return;
    const dark = getComputedStyle(document.documentElement).colorScheme === "dark";
    map = L.map("d-map", { zoomControl: false, attributionControl: true, scrollWheelZoom: false });
    L.tileLayer(`https://{s}.basemaps.cartocdn.com/${dark ? "dark_all" : "light_all"}/{z}/{x}/{y}{r}.png`, {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>',
    }).addTo(map);
    const line = L.polyline(route, { color: css("--c-strain"), weight: 4, opacity: 0.95 }).addTo(map);
    L.circleMarker(route[0], { radius: 6, color: css("--card"), weight: 2, fillColor: css("--c-recovery"), fillOpacity: 1 }).addTo(map);
    L.circleMarker(route.at(-1), { radius: 6, color: css("--card"), weight: 2, fillColor: css("--c-bad"), fillOpacity: 1 }).addTo(map);
    map.fitBounds(line.getBounds(), { padding: [24, 24] });
  }

  // ---------- trends ----------
  let RANGE = Number(ls.get("trend-range", "84")) || 84;
  function renderTrends(data) {
    document.querySelectorAll("[data-range]").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.range) === RANGE)));
    const end = data.summary?.date || isoDay(new Date());
    const days = data.days || {};
    const start = addDays(end, -RANGE + 1);

    // weekly running distance
    const weeks = [];
    for (let m = mondayOf(start); m <= end; m = addDays(m, 7)) weeks.push(m);
    const wv = weeks.map((m) => ((data.weeks || {})[m]?.run_m || 0) / 1000);
    const done = wv.slice(0, -1).filter((v) => v > 0);
    $("week-total").textContent = done.length ? `avg ${(done.reduce((a, b) => a + b, 0) / done.length).toFixed(1)} km/week` : "";
    Charts.bars($("chart-weeks"), { labels: weeks, values: wv, color: css("--c-strain"), unit: "km", fmt: (v) => v.toFixed(v >= 10 ? 0 : 1), xfmt: fmtShort, tipfmt: (m) => "Week of " + fmtShort(m), label: "Weekly running distance" });

    // records
    const R = data.records || {};
    const rec = (key, label, fmtV) => R[key] ? `<div class="record ${R[key].id ? "link" : ""}" data-id="${esc(R[key].id || "")}"><div class="k">${esc(label)}</div><div class="v">${esc(fmtV(R[key].value, R[key]))}</div><div class="d">${key === "biggest_week_m" ? "Week of " : ""}${esc(fmtShort(R[key].date))}${R[key].name && key !== "biggest_week_m" ? " · " + esc(R[key].name) : ""}</div></div>` : "";
    const lifts = Object.keys(R).filter((k) => k.startsWith("lift_")).map((k) => rec(k, R[k].exercise || "Lift", (v, r) => `${v} kg × ${r.reps || "?"}`));
    const html = [
      rec("best_1k", "Fastest 1 km", (v) => clock(v)),
      rec("best_5k", "Fastest 5 km", (v) => clock(v)),
      rec("best_10k", "Fastest 10 km", (v) => clock(v)),
      rec("best_half", "Fastest half", (v) => clock(v)),
      rec("longest_run_m", "Longest run", (v) => km(v) + " km"),
      rec("biggest_week_m", "Biggest week", (v) => km(v) + " km"),
      rec("max_vo2", "Best VO2 max", (v) => v),
      rec("longest_ride_m", "Longest ride", (v) => km(v) + " km"),
      ...lifts,
    ].join("");
    $("records").innerHTML = html || '<p class="empty">Records appear after your first runs with splits.</p>';
    $("records").querySelectorAll(".record.link").forEach((el) => el.addEventListener("click", () => openWorkout(el.dataset.id)));

    // VO2 max: per run in range, else monthly
    const runs = (data.workouts || []).filter((w) => KIND(w) === "run" && num(w.vo2_max) && w.date >= start).sort((a, b) => a.date.localeCompare(b.date));
    if (runs.length >= 2) Charts.line($("chart-vo2"), { labels: runs.map((w) => w.date), values: runs.map((w) => num(w.vo2_max)), color: css("--c-strain"), xfmt: fmtShort, fmt: (v) => v.toFixed(0), unit: "ml/kg/min", label: "VO2 max" });
    else {
      const ms = Object.entries(data.months || {}).filter(([m, v]) => num(v.vo2_max) && m >= start.slice(0, 7));
      Charts.line($("chart-vo2"), { labels: ms.map(([m]) => m), values: ms.map(([, v]) => v.vo2_max), color: css("--c-strain"), xfmt: fmtMonth, unit: "ml/kg/min", label: "VO2 max" });
    }
    const ltD = Object.keys(days).sort().filter((d) => d >= start && num(days[d].lactate_threshold?.pace_s_km));
    if (ltD.length >= 2) Charts.line($("chart-lt"), { labels: ltD, values: ltD.map((d) => num(days[d].lactate_threshold.pace_s_km)), color: css("--c-hrv"), invert: true, fmt: pace, xfmt: fmtShort, unit: "/km", label: "Lactate threshold pace" });
    else {
      const ms = Object.entries(data.months || {}).filter(([m, v]) => num(v.lt_pace_s_km) && m >= start.slice(0, 7));
      Charts.line($("chart-lt"), { labels: ms.map(([m]) => m), values: ms.map(([, v]) => v.lt_pace_s_km), color: css("--c-hrv"), invert: true, fmt: pace, xfmt: fmtMonth, unit: "/km", label: "Lactate threshold pace" });
    }

    const r = range(end, Math.min(RANGE, 365));
    const hrv = r.map((d) => num(days[d]?.hrv_ms ?? days[d]?.hrv_sdnn_ms));
    const hv = hrv.filter((v) => v !== undefined);
    const mean = hv.reduce((a, b) => a + b, 0) / (hv.length || 1);
    const sd = Math.sqrt(hv.reduce((a, b) => a + (b - mean) ** 2, 0) / (hv.length || 1));
    Charts.line($("chart-hrv"), { labels: r, values: hrv, color: css("--c-hrv"), band: hv.length > 4 ? { lo: mean - sd, hi: mean + sd } : null, unit: "ms", xfmt: fmtShort, label: "HRV" });
    Charts.line($("chart-rhr"), { labels: r, values: r.map((d) => num(days[d]?.rhr)), color: css("--c-hr"), unit: "bpm", xfmt: fmtShort, label: "Resting heart rate" });

    const nights = range(end, Math.min(RANGE, 30));
    const stage = (k) => nights.map((d) => num(days[d]?.sleep?.[k]) || 0);
    const stacks = [
      { name: "Deep", color: css("--s-deep"), values: stage("deep_min") },
      { name: "REM", color: css("--s-rem"), values: stage("rem_min") },
      { name: "Light", color: css("--s-light"), values: stage("light_min") },
      { name: "Awake", color: css("--s-awake"), values: stage("awake_min") },
    ];
    $("sleep-legend").innerHTML = stacks.map((s) => `<span><i style="background:${s.color}"></i>${s.name}</span>`).join("");
    Charts.stacked($("chart-sleep"), { labels: nights, stacks, fmt: (m) => hm(m), ticks: [120, 240, 360, 480], min: 540, xfmt: (d) => D(d).getDate(), tipfmt: fmtShort, label: "Sleep stages per night" });
  }

  // ---------- coach text helpers ----------
  function mdLite(text) {
    const lines = esc(text || "").split("\n");
    let html = "", inList = false;
    for (const raw of lines) {
      const line = raw.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|\W)\*(.+?)\*(?=\W|$)/g, "$1<em>$2</em>");
      if (/^\s*[-*] /.test(raw)) { if (!inList) { html += "<ul>"; inList = true; } html += `<li>${line.replace(/^\s*[-*] /, "")}</li>`; continue; }
      if (inList) { html += "</ul>"; inList = false; }
      if (/^#{1,4} /.test(raw)) html += `<h4>${line.replace(/^#{1,4} /, "")}</h4>`;
      else if (line.trim()) html += `<p>${line}</p>`;
    }
    return html + (inList ? "</ul>" : "");
  }
  window.mdLite = mdLite;

  let coachText = "";
  async function copyCoach() {
    try { await navigator.clipboard.writeText(coachText); }
    catch {
      const t = document.createElement("textarea"); t.value = coachText; document.body.appendChild(t);
      t.select(); document.execCommand("copy"); t.remove();
    }
    $("copy-ok").hidden = false; setTimeout(() => { $("copy-ok").hidden = true; }, 2500);
  }

  // ---------- Refresh now: run the daily job on GitHub ----------
  let refreshing = false;
  async function refreshNow() {
    const btn = $("refresh-now"), msg = $("refresh-status");
    const say = (t) => { msg.hidden = !t; msg.textContent = t || ""; };
    if (refreshing) return;
    if (!GH.token() || !GH.repo()) {
      const p = store.get(); if (p) await load(p);
      say("Reloaded. To fetch new watch data on demand, add a GitHub token in Coach > settings.");
      return;
    }
    refreshing = true; btn.classList.add("busy"); btn.disabled = true;
    try {
      const startedAt = Date.now() - 5000;
      const res = await GH.api("/actions/workflows/daily.yml/dispatches", { method: "POST", body: JSON.stringify({ ref: "main" }) });
      if (!res.ok) throw new Error(res.status === 403 || res.status === 404 ? "the token needs Actions: read and write" : `HTTP ${res.status}`);
      say("Fetching your latest data from the watch. This takes about two minutes...");
      let run = null;
      for (let i = 0; i < 40; i++) {
        await new Promise((r) => setTimeout(r, 8000));
        const j = await (await GH.api("/actions/workflows/daily.yml/runs?event=workflow_dispatch&per_page=1")).json();
        run = j.workflow_runs?.[0];
        if (run && new Date(run.created_at).getTime() >= startedAt && run.status === "completed") break;
      }
      if (run?.conclusion !== "success") say("The update finished with a problem. Showing the latest data that was saved.");
      else say("Updated.");
      await new Promise((r) => setTimeout(r, 4000));
      const p = store.get(); if (p) await load(p);
      setTimeout(() => say(""), 6000);
    } catch (e) {
      say("Could not start an update: " + e.message + ".");
    } finally {
      refreshing = false; btn.classList.remove("busy"); btn.disabled = false;
    }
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

  // ---------- tabs, theme, wiring ----------
  function switchTab(name) {
    document.querySelectorAll(".tabs [data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
    document.querySelectorAll("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== name; });
    $("title").textContent = { today: "Today", activity: "Activity", trends: "Trends", coach: "Coach" }[name];
    ls.set("tab", name);
    Charts.hideTip();
    window.scrollTo({ top: 0 });
    if (name === "trends" && DATA) renderTrends(DATA);  // charts size themselves to the visible card
  }
  window.switchTab = switchTab;
  document.querySelectorAll(".tabs [data-tab]").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));
  document.querySelectorAll("[data-range]").forEach((b) => b.addEventListener("click", () => { RANGE = Number(b.dataset.range); ls.set("trend-range", String(RANGE)); if (DATA) renderTrends(DATA); }));
  $("theme").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next; ls.set("theme", next);
    if (DATA) render();
  });
  $("unlock").addEventListener("submit", (e) => { e.preventDefault(); load($("pass").value); });
  $("refresh-now").addEventListener("click", refreshNow);
  $("copy-coach").addEventListener("click", copyCoach);
  $("forget").addEventListener("click", () => { store.clear(); showLock(); });
  $("detail-back").addEventListener("click", closeWorkout);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("detail").hidden) closeWorkout(); });
  document.addEventListener("visibilitychange", () => { if (!document.hidden && store.get() && !refreshing && $("detail").hidden) load(store.get()); });
  let rz;
  window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => { if (DATA && !document.querySelector('[data-panel="trends"]').hidden) renderTrends(DATA); }, 200); });
  window.Coach?.init?.();
  switchTab(ls.get("tab", "today"));
  const saved = store.get();
  saved ? load(saved) : showLock();
  window.openWorkout = openWorkout;
})();
