/* AI coach: daily plan-aware note + chat.
 *
 * The daily note is written by the scheduled GitHub job (GEMINI_API_KEY secret), so it is ready
 * without opening any device. Your plan is saved encrypted in the repo (data/plan.enc) so every
 * device and the daily job share it; saving needs a GitHub token on the device (Coach settings).
 * Chat runs on the device with the API key stored in local storage, straight to the AI provider.
 * Privacy: on Gemini's free tier Google may use prompts and answers to improve its products and
 * human reviewers may read them. Enabling billing on the Google project, or switching to a Claude
 * model, avoids that.
 * Plain fetch is used because this page has no build step to bundle an SDK.
 */
(() => {
  const K = { key: "coach-api-key", gkey: "coach-gemini-key", model: "coach-model", plan: "coach-plan", chat: "coach-chat", note: "coach-note", profile: "coach-profile", planAt: "coach-plan-updated", gh: "coach-github-token" };
  // Gemini works on Google's free tier; Claude models need prepaid Anthropic API credit.
  const MODELS = [
    ["gemini-3.8-flash", "Gemini 3.8 Flash (free tier)"],
    ["gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (free tier, higher limits, lighter)"],
    ["claude-sonnet-5-5", "Claude Sonnet 5.5 (paid, about $1-2 a month)"],
    ["claude-haiku-5-5", "Claude Haiku 5.5 (paid, about $0.10 a month)"],
    ["claude-opus-5-5", "Claude Opus 5.5 (paid, about 2x Sonnet)"],
  ];
  const GEMINI_BACKUP = "gemini-3.5-flash-lite";
  const isGemini = (m) => m.startsWith("gemini");
  const get = (k, d = "") => { try { return localStorage.getItem(k) ?? d; } catch { return d; } };
  const set = (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } };
  const $ = (id) => document.getElementById(id);

  const SYSTEM = `You are an experienced running and endurance coach working one-to-one with an athlete.
You receive their watch data (sleep, HRV, resting heart rate, stress, readiness, workouts) as Markdown tables and their current training plan.
Coach like a thoughtful human coach: specific, encouraging, honest about risk.
- Base every recommendation on the data: compare today's HRV, resting HR and sleep with their own recent normal, and look at the last 7-14 days of load.
- Follow the plan by default. Adjust it when recovery data or missed sessions call for it, and say exactly what changes and why.
- Give concrete sessions: distance or duration, target pace or heart-rate zone, warm-up and cool-down.
- Flag illness or overtraining signs clearly, and suggest seeing a professional for pain or injury.
- Keep answers short and scannable: a few short paragraphs or bullets, no long preamble.
- When the athlete agrees to a plan change, end your reply with the full updated plan inside <plan>...</plan> tags so the app can save it.`;

  let data = null;
  const todayISO = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD in local time

  // ---------- plan sync (encrypted file in the repo) ----------
  function repo() {
    if (window.ZEPP_REPO) return window.ZEPP_REPO;
    const m = location.hostname.match(/^([^.]+)\.github\.io$/);
    const name = location.pathname.split("/").filter(Boolean)[0];
    return m && name ? `${m[1]}/${name}` : "";
  }
  const b64 = (bytes) => btoa(String.fromCharCode(...bytes));
  async function encrypt(obj, passphrase) {
    const salt = crypto.getRandomValues(new Uint8Array(16)), iv = crypto.getRandomValues(new Uint8Array(12)), iter = 250000;
    const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(passphrase), "PBKDF2", false, ["deriveKey"]);
    const key = await crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations: iter }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt"]);
    const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, new TextEncoder().encode(JSON.stringify(obj))));
    return JSON.stringify({ v: 1, kdf: "PBKDF2-SHA256", iter, salt: b64(salt), iv: b64(iv), ct: b64(ct) });
  }
  async function pushPlan() {
    const token = get(K.gh).trim(), r = repo(), pass = get("zepp-daily-passphrase");
    if (!token || !r) return "Saved on this device. Add a GitHub token in Coach settings to sync it to your other devices and the daily job.";
    if (!pass) return "Saved on this device. Unlock the dashboard first to sync it.";
    const url = `https://api.github.com/repos/${r}/contents/data/plan.enc`;
    const headers = { authorization: `Bearer ${token}`, accept: "application/vnd.github+json" };
    const cur = await fetch(url, { headers, cache: "no-store" });
    const sha = cur.ok ? (await cur.json()).sha : undefined;
    const blob = await encrypt({ ...extras(), plan: get(K.plan), profile: get(K.profile), updated: get(K.planAt) }, pass);
    const res = await fetch(url, { method: "PUT", headers, body: JSON.stringify({ message: "Update encrypted training plan", content: btoa(blob), sha }) });
    if (res.status === 401 || res.status === 403 || res.status === 404) return "Saved on this device, but GitHub refused the token. It needs Contents: read and write on " + r + ".";
    if (!res.ok) return `Saved on this device, but syncing failed (HTTP ${res.status}).`;
    return "Saved and synced. Tomorrow's note will use it.";
  }
  async function savePlan(plan, profile) {
    set(K.plan, plan); set(K.profile, profile); set(K.planAt, new Date().toISOString());
    $("coach-plan").value = plan; $("coach-profile").value = profile;
    try { return await pushPlan(); } catch (e) { return "Saved on this device, but syncing failed: " + e.message; }
  }
  // Strength weights, exercise names and sport names travel in the same encrypted file as the plan.
  const EXTRA_KEYS = ["set_edits", "exercise_names", "sport_names"];
  function extras() { try { return JSON.parse(get("coach-extras", "{}")) || {}; } catch { return {}; } }
  async function saveExtras(mutate) {
    const x = extras(); mutate(x);
    set("coach-extras", JSON.stringify(Object.fromEntries(EXTRA_KEYS.filter((k) => x[k]).map((k) => [k, x[k]]))));
    set(K.planAt, new Date().toISOString());
    try { return await pushPlan(); } catch (e) { return "Saved on this device, but syncing failed: " + e.message; }
  }
  function adoptServerPlan() {
    const p = data?.plan;
    if (!p?.updated || (get(K.planAt) && get(K.planAt) >= p.updated)) return;
    set("coach-extras", JSON.stringify(Object.fromEntries(EXTRA_KEYS.filter((k) => p[k]).map((k) => [k, p[k]]))));
    set(K.plan, p.plan || ""); set(K.profile, p.profile || ""); set(K.planAt, p.updated);
    $("coach-plan").value = p.plan || ""; $("coach-profile").value = p.profile || "";
  }

  function mdLite(text) {
    const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
    const lines = esc(text).split("\n");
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

  function context() {
    const plan = get(K.plan).trim() || "(No plan saved yet. Ask the athlete for their goal race, date and weekly availability.)";
    const profile = get(K.profile).trim();
    const today = new Date().toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
    return `Today is ${today}.\n\n## Athlete notes\n${profile || "(none)"}\n\n## Current training plan\n${plan}\n\n${data?.coach_md || "(No watch data available.)"}`;
  }

  async function ask(messages) {
    const model = get(K.model, MODELS[0][0]);
    if (!isGemini(model)) return askClaude(messages, model);
    try { return await askGemini(messages, model); }
    catch (e) {
      // Free quota for one model is separate from the other, so try the lighter model once.
      if (e.retryable && model !== GEMINI_BACKUP) return (await askGemini(messages, GEMINI_BACKUP)) + "\n\n*(Answered by Gemini Flash-Lite: today's free quota for your main model is used up.)*";
      throw e;
    }
  }

  async function askGemini(messages, model) {
    const key = get(K.gkey);
    if (!key) throw new Error("Add your Gemini API key in Coach settings first (free at aistudio.google.com).");
    const body = {
      systemInstruction: { parts: [{ text: SYSTEM + "\n\n" + context() }] },
      contents: messages.map((m) => ({ role: m.role === "assistant" ? "model" : "user", parts: [{ text: m.content }] })),
      generationConfig: { maxOutputTokens: 4000 },
    };
    const res = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${encodeURIComponent(model)}:generateContent`, {
      method: "POST", headers: { "content-type": "application/json", "x-goog-api-key": key }, body: JSON.stringify(body),
    });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(j?.error?.message || `HTTP ${res.status}`);
      if (res.status === 429) { err.message = "Today's free Gemini quota is used up. It resets at midnight Pacific time, or enable billing on your Google project to lift the limit."; err.retryable = true; }
      if (res.status === 404) err.retryable = true;
      if (res.status === 400 && /API key/i.test(err.message)) err.message = "The Gemini API key was rejected. Check it in Coach settings.";
      throw err;
    }
    if (j.promptFeedback?.blockReason) throw new Error("Gemini blocked that request. Try rephrasing.");
    const parts = j.candidates?.[0]?.content?.parts || [];
    const text = parts.filter((p) => !p.thought && p.text).map((p) => p.text).join("\n").trim();
    if (!text) throw new Error("Gemini returned an empty answer. Try again.");
    return text;
  }

  async function askClaude(messages, model) {
    const key = get(K.key);
    if (!key) throw new Error("Add your Anthropic API key in Coach settings first.");
    const body = {
      model, max_tokens: 4000,
      output_config: { effort: "medium" },
      system: [{ type: "text", text: SYSTEM }, { type: "text", text: context(), cache_control: { type: "ephemeral" } }],
      messages,
    };
    const headers = {
      "content-type": "application/json",
      "x-api-key": key,
      "anthropic-version": "2023-06-01",
      "anthropic-dangerous-direct-browser-access": "true",
    };
    if (model !== "claude-haiku-5-5") { // server-side fallback if a request is declined
      headers["anthropic-beta"] = "server-side-fallback-2026-07-01";
      body.fallbacks = "default";
    }
    const res = await fetch("https://api.anthropic.com/v1/messages", { method: "POST", headers, body: JSON.stringify(body) });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = j?.error?.message || `HTTP ${res.status}`;
      if (res.status === 401) throw new Error("The API key was rejected. Check it in Coach settings.");
      if (res.status === 400 && /credit/i.test(msg)) throw new Error("Your API credit balance is empty. Top up in the Claude Console.");
      throw new Error(msg);
    }
    if (j.stop_reason === "refusal") throw new Error("The coach declined to answer that. Try rephrasing.");
    return (j.content || []).filter((b) => b.type === "text").map((b) => b.text).join("\n").trim();
  }

  async function savePlanFrom(text) {
    const m = text.match(/<plan>([\s\S]*?)<\/plan>/);
    if (!m) return text;
    const msg = await savePlan(m[1].trim(), get(K.profile));
    return text.replace(m[0], "").trim() + "\n\n*Plan updated. " + msg + "*";
  }

  // ---------- daily note ----------
  async function dailyNote(force = false) {
    const box = $("coach-note");
    const server = data?.coach_note;
    const planChanged = get(K.planAt) && data?.updated && get(K.planAt) > data.updated;
    const byline = (n) => `<p class="muted small">Written by the daily job with ${n.model}${n.date === todayISO() ? "" : " on " + n.date}.</p>`;
    if (!box) return;
    const needKey = isGemini(get(K.model, MODELS[0][0])) ? K.gkey : K.key;
    const deviceKey = !!get(needKey);
    // Prefer today's note from the daily job; write one here only when asked, or when the plan changed since.
    if (server && !force && (server.date === todayISO() || !deviceKey) && !(planChanged && deviceKey)) {
      box.innerHTML = mdLite(server.text) + byline(server) + (planChanged ? '<p class="muted small">Your plan changed after this note. The next daily run will use it.</p>' : "");
      return;
    }
    if (!deviceKey) {
      box.innerHTML = '<p class="muted">No coaching note yet. Add the GEMINI_API_KEY repository secret on GitHub and the daily job will write one every morning.</p>';
      return;
    }
    const stamp = (data?.updated || "") + "|" + new Date().toDateString();
    let cached = null;
    try { cached = JSON.parse(get(K.note, "null")); } catch { /* ignore */ }
    if (!force && cached?.stamp === stamp) { box.innerHTML = mdLite(cached.text); return; }
    box.innerHTML = '<p class="muted">Your coach is reviewing last night and your plan...</p>';
    try {
      const text = await ask([{ role: "user", content: "Give me today's coaching note: how recovered I am, what today's session should be (or rest), and any change to the rest of this week. Keep it under 200 words." }]);
      set(K.note, JSON.stringify({ stamp, text }));
      box.innerHTML = mdLite(text);
    } catch (e) {
      box.innerHTML = `<p class="error">${e.message}</p>` + (cached ? mdLite(cached.text) : "");
    }
  }

  // ---------- chat ----------
  function history() { try { return JSON.parse(get(K.chat, "[]")); } catch { return []; } }
  function renderChat() {
    const h = history();
    $("chat-log").innerHTML = h.length
      ? h.map((m) => `<div class="msg ${m.role}">${m.role === "user" ? mdLite(m.content) : mdLite(m.content)}</div>`).join("")
      : '<p class="muted small">Ask anything: "Can I swap Saturday\'s long run to Sunday?", "Why is my HRV down?", "Build me a 12-week half marathon plan".</p>';
    $("chat-log").scrollTop = $("chat-log").scrollHeight;
  }
  async function send(e) {
    e.preventDefault();
    const input = $("chat-input"), text = input.value.trim();
    if (!text) return;
    input.value = "";
    const h = history().concat({ role: "user", content: text });
    set(K.chat, JSON.stringify(h)); renderChat();
    $("chat-send").disabled = true;
    try {
      const reply = await savePlanFrom(await ask(h.slice(-20)));
      set(K.chat, JSON.stringify(h.concat({ role: "assistant", content: reply })));
    } catch (err) {
      set(K.chat, JSON.stringify(h.concat({ role: "assistant", content: "_Error: " + err.message + "_" })));
    }
    $("chat-send").disabled = false; renderChat();
  }

  // ---------- settings ----------
  function initSettings() {
    $("coach-model").innerHTML = MODELS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("");
    $("coach-model").value = get(K.model, MODELS[0][0]);
    $("coach-key").value = get(K.key);
    $("coach-gkey").value = get(K.gkey);
    $("coach-plan").value = get(K.plan);
    $("coach-profile").value = get(K.profile);
    $("coach-gh").value = get(K.gh);
    $("coach-save").addEventListener("click", async () => {
      set(K.key, $("coach-key").value.trim()); set(K.gkey, $("coach-gkey").value.trim()); set(K.model, $("coach-model").value);
      set(K.gh, $("coach-gh").value.trim());
      const planEdited = $("coach-plan").value !== get(K.plan) || $("coach-profile").value !== get(K.profile);
      $("coach-saved").textContent = "Saving..."; $("coach-saved").hidden = false;
      $("coach-saved").textContent = planEdited ? await savePlan($("coach-plan").value, $("coach-profile").value) : "Saved";
      setTimeout(() => { $("coach-saved").hidden = true; }, 6000);
    });
    $("coach-refresh").addEventListener("click", () => dailyNote(true));
    $("chat-form").addEventListener("submit", send);
    $("chat-clear").addEventListener("click", () => { set(K.chat, "[]"); renderChat(); });
    $("coach-backup").addEventListener("click", async () => {
      const backup = `# Coach backup\n\n## Athlete notes\n${get(K.profile)}\n\n## Plan\n${get(K.plan)}\n`;
      try { await navigator.clipboard.writeText(backup); $("coach-saved").textContent = "Plan copied"; $("coach-saved").hidden = false; } catch { /* ignore */ }
    });
  }

  window.Coach = {
    init() { initSettings(); renderChat(); },
    onData(d) { data = d; adoptServerPlan(); dailyNote(false); },
    saveExtras,
    prefill(text) { const i = $("chat-input"); i.value = text; i.focus(); },
  };
})();
