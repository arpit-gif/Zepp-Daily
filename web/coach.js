/* AI coach: daily plan-aware note + chat, running on your own device.
 *
 * The API key, your training plan and the chat history stay on this device (local storage).
 * Requests go straight from the app to the AI provider (Google Gemini or Anthropic); nothing passes through GitHub.
 * Privacy: on Gemini's free tier Google may use prompts and answers to improve its products and
 * human reviewers may read them. Enabling billing on the Google project, or switching to a Claude
 * model, avoids that.
 * Plain fetch is used because this page has no build step to bundle an SDK.
 */
(() => {
  const K = { key: "coach-api-key", gkey: "coach-gemini-key", model: "coach-model", plan: "coach-plan", chat: "coach-chat", note: "coach-note", profile: "coach-profile" };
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
    const needKey = isGemini(get(K.model, MODELS[0][0])) ? K.gkey : K.key;
    if (!get(needKey)) { box.innerHTML = '<p class="muted">Add a free Gemini API key in Coach settings below to get a daily coaching note.</p>'; return; }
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
    $("coach-gkey").value = get(K.gkey);
    $("coach-plan").value = get(K.plan);
    $("coach-profile").value = get(K.profile);
    $("coach-save").addEventListener("click", () => {
      set(K.key, $("coach-key").value.trim()); set(K.gkey, $("coach-gkey").value.trim()); set(K.model, $("coach-model").value);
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
