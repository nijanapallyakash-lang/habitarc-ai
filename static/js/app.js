// HabitArc AI: progressive enhancement. Every action also works without JS.
(function () {
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const toastEl = document.getElementById("toast");
  let toastTimer;

  function toast(msg, isError) {
    toastEl.textContent = msg;
    toastEl.classList.toggle("error", !!isError);
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2600);
  }

  const OFFLINE = "Couldn't reach the server. Is \u201cpython app.py\u201d still running?";

  async function post(url, body) {
    let res;
    try {
      res = await fetch(url, {
      method: "POST",
      headers: { "X-CSRF-Token": csrf, "X-Requested-With": "fetch", "Accept": "application/json",
                 ...(body instanceof FormData ? {} : { "Content-Type": "application/json" }) },
      body: body instanceof FormData ? body : JSON.stringify(body || {}),
      credentials: "same-origin",
    });
    } catch (e) {
      const err = new Error(OFFLINE);
      err.network = true;
      throw err;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "Something went wrong. Please try again.");
    return data;
  }

  // Render coaching safely (textContent only: AI text is never injected as HTML)
  function renderCoach(target, note) {
    target.replaceChildren();
    const wrap = el("div", "coach-body");
    wrap.append(el("h4", "coach-headline", note.headline), el("p", "coach-insight", note.insight));
    if (note.actions && note.actions.length) {
      const ol = el("ol", "coach-actions");
      note.actions.forEach((a) => ol.append(el("li", null, a)));
      wrap.append(ol);
    }
    if (note.encouragement) wrap.append(el("p", "coach-encourage", note.encouragement));
    const meta = el("div", "coach-meta");
    meta.append(el("span", "source-badge " + note.source, note.source === "ai" ? "Llama-3.1 8B · Groq" : "Offline coach"));
    wrap.append(meta);
    target.append(wrap);
  }
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function loading(target, text) {
    target.hidden = false;
    target.replaceChildren(el("div", "coach-loading", text || "Your coach is thinking…"));
  }

  // Toggle panels (new-habit form)
  document.querySelectorAll("[data-toggle]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const t = document.querySelector(btn.dataset.toggle);
      t.classList.toggle("open");
      if (t.classList.contains("open")) (t.querySelector("input:not([type=hidden])") || {}).focus?.();
    })
  );

  // Filter chips
  const chips = document.querySelectorAll(".chip[data-filter]");
  chips.forEach((chip) =>
    chip.addEventListener("click", () => {
      chips.forEach((c) => c.classList.toggle("active", c === chip));
      const f = chip.dataset.filter;
      document.querySelectorAll(".habit[data-habit]").forEach((li) => {
        const show = f === "all" || (f === "pending" ? !li.classList.contains("done") : li.dataset.category === f);
        li.hidden = !show;
      });
    })
  );

  // One-tap check-in on the dashboard
  function refreshHero() {
    const all = document.querySelectorAll(".habit[data-habit]");
    const done = document.querySelectorAll(".habit.done[data-habit]").length;
    const ring = document.querySelector("[data-ring] svg");
    if (!ring || !all.length) return;
    const pct = Math.round((100 * done) / all.length);
    const fill = ring.querySelector(".ring-fill");
    const c = parseFloat(fill.getAttribute("stroke-dasharray"));
    fill.setAttribute("stroke-dashoffset", c * (1 - pct / 100));
    ring.querySelector(".ring-label").textContent = done + "/" + all.length;
    const stat = document.querySelector('[data-stat="done"]');
    if (stat) stat.firstChild.textContent = pct;
    const sub = document.querySelector("[data-stat-sub]");
    if (sub) sub.textContent = done + " of " + all.length + " habits";
    const left = all.length - done;
    const title = document.querySelector("[data-hero-title]");
    if (title) title.textContent = left ? left + " habit" + (left === 1 ? "" : "s") + " left today" : "All done for today";
    const todo = document.querySelector('.chip[data-filter="pending"] span');
    if (todo) todo.textContent = left;
  }
  document.querySelectorAll(".habit .check-form").forEach((form) =>
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const li = form.closest(".habit");
      const btn = form.querySelector("button");
      btn.disabled = true;
      try {
        const data = await post(form.action, new FormData(form));
        const done = data.metrics.done_today;
        li.classList.toggle("done", done);
        form.querySelector('[name="undo"]').value = done ? "1" : "0";
        btn.setAttribute("aria-pressed", done);
        li.querySelector("[data-streak]").textContent = data.metrics.current_streak;
        li.querySelector(".streak").classList.toggle("hot", data.metrics.current_streak >= 3);
        li.querySelector(".week").textContent = data.metrics.this_week + "/" + data.metrics.weekly_target + " this week";
        const today = li.querySelector(".d.today");
        if (today) today.classList.toggle("on", done);
        refreshHero();
        toast(data.message);
      } catch (err) {
        if (err.network) { HTMLFormElement.prototype.submit.call(form); return; }  // fall back to a normal post
        toast(err.message, true);
      } finally {
        btn.disabled = false;
      }
    })
  );

  // "Coach me" on dashboard rows
  document.querySelectorAll("[data-coach]").forEach((btn) =>
    btn.addEventListener("click", async () => {
      const id = btn.dataset.coach;
      const target = document.getElementById("coach-" + id);
      if (!target.hidden && target.dataset.loaded) { target.hidden = true; return; }
      loading(target);
      btn.disabled = true;
      try {
        renderCoach(target, await post("/api/habits/" + id + "/coach"));
        target.dataset.loaded = "1";
      } catch (err) {
        target.replaceChildren(el("p", "muted", err.message));
      } finally {
        btn.disabled = false;
      }
    })
  );

  // Coaching form on the habit detail page (with optional "what's in the way")
  document.querySelectorAll("[data-coach-form]").forEach((form) =>
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = form.dataset.coachForm;
      const target = document.getElementById("coach-" + id);
      const btn = form.querySelector("button");
      loading(target);
      btn.disabled = true;
      try {
        renderCoach(target, await post("/api/habits/" + id + "/coach", { focus: form.focus.value }));
      } catch (err) {
        target.replaceChildren(el("p", "muted", err.message));
      } finally {
        btn.disabled = false;
      }
    })
  );

  // Refresh the daily brief
  const refresh = document.querySelector("[data-refresh-brief]");
  if (refresh) {
    refresh.addEventListener("submit", async (e) => {
      e.preventDefault();
      const target = document.getElementById("daily-brief");
      const btn = refresh.querySelector("button");
      loading(target, "Writing today's brief…");
      btn.disabled = true;
      try { renderCoach(target, await post(refresh.action)); }
      catch (err) { target.replaceChildren(el("p", "muted", err.message)); }
      finally { btn.disabled = false; }
    });
  }

  // Confirm destructive actions
  document.querySelectorAll("form[data-confirm]").forEach((f) =>
    f.addEventListener("submit", (e) => { if (!confirm(f.dataset.confirm)) e.preventDefault(); })
  );

  // Auto-hide flash messages
  setTimeout(() => document.querySelectorAll(".flash.success").forEach((f) => f.remove()), 5000);
})();
