/* AI coach: daily plan-aware note + chat, running on your own device.
 *
 * The API key, your training plan and the chat history stay on this device (local storage).
 * Requests go straight from the app to the AI provider; nothing passes through GitHub.
 * Plain fetch is used because this page has no build step to bundle an SDK.
 */
(() => {
  const K = { key: "coach-api-key", model: "coach-model", plan: "coach-plan", chat: "coach-chat", note: "coach-note", profile: "coach-profile" };
  const MODELS = [
    ["claude-sonnet-5-5", "Claude Sonnet 5.5 (recommended)"],
    ["claude-haiku-5-5", "Claude Haiku 5.5 (cheapest)"],
    ["claude-opus-5-5", "Claude Opus 5.5 (deepest, ~2x Sonnet cost)"],
  ];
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
    const key = get(K.key);
    if (!key) throw new Error("Add your API key in Coach settings first.");
    const model = get(K.model, MODELS[0][0]);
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

  function savePlanFrom(text) {
    const m = text.match(/<plan>([\s\S]*?)<\/plan>/);
    if (!m) return text;
    set(K.plan, m[1].trim());
    $("coach-plan").value = m[1].trim();
    return text.replace(m[0], "").trim() + "\n\n*Plan updated and saved.*";
  }

  // ---------- daily note ----------
  async function dailyNote(force = false) {
    const box = $("coach-note");
    if (!get(K.key)) { box.innerHTML = '<p class="muted">Add your API key in Coach settings below to get a daily coaching note.</p>'; return; }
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
      const reply = savePlanFrom(await ask(h.slice(-20)));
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
    $("coach-plan").value = get(K.plan);
    $("coach-profile").value = get(K.profile);
    $("coach-save").addEventListener("click", () => {
      set(K.key, $("coach-key").value.trim()); set(K.model, $("coach-model").value);
      set(K.plan, $("coach-plan").value); set(K.profile, $("coach-profile").value);
      $("coach-saved").hidden = false; setTimeout(() => { $("coach-saved").hidden = true; }, 2000);
      dailyNote(true);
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
    onData(d) { data = d; dailyNote(false); },
  };
})();
