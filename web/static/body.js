// Body figures: the muscle summary at the bottom of workout and "My workouts" cards, and the
// exercise info dialog. The server draws the figures (SVG); this only places them.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const nf = new Intl.NumberFormat("en-GB", {maximumFractionDigits: 1});
  const fmtDate = new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "numeric"});
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const theme = () => (dark.matches ? "dark" : "light");
  const esc = (s) => String(s ?? "").replace(
      /[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"}[c]));
  const withTheme = (url) => `${url}${url.includes("?") ? "&" : "?"}theme=${theme()}`;
  const kg = (v) => `${nf.format(v)} kg`;

  // ---------- card summaries ----------

  // A placeholder for the bottom of a card; filled when it scrolls into view.
  // base: "/workouts/<start>" or "/templates/<id>"; planned: a template (numbers are the plan's).
  function placeholder(base, planned = false) {
    return `<div class="musc" data-musc="${esc(base)}"${planned ? " data-planned" : ""}></div>`;
  }

  const seen = new WeakSet();
  const io = "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
    for (const e of entries)
      if (e.isIntersecting) {
        io.unobserve(e.target);
        fill(e.target);
      }
  }, {rootMargin: "300px"}) : null;

  function watch(root = document) {
    for (const el of root.querySelectorAll("[data-musc]")) {
      if (seen.has(el)) continue;
      seen.add(el);
      if (io) io.observe(el);
      else fill(el);
    }
  }

  function figure(url, kind, k) {
    const label = kind === "cardio" ? "Cardio" : "Strength";
    const prim = k.primary.join(", "), sec = k.secondary.join(", ");
    const alt = `${label}: ${prim || "no muscles"}${sec ? `; secondary: ${sec}` : ""}`;
    return `<figure class="musc-fig ${kind}">
      <img data-body-src="${esc(url)}" src="${esc(withTheme(url))}" alt="${
        esc(alt)}" width="240" height="240" loading="lazy">
      <figcaption><b>${label}</b>
        ${prim ? `<span>${esc(prim)}</span>` : ""}
        ${sec ? `<span class="muted">Also: ${esc(sec)}</span>` : ""}</figcaption></figure>`;
  }

  function mins(m) {
    const h = Math.floor(m / 60), r = Math.round(m - h * 60);
    return h ? `${h} h ${r} min` : `${Math.round(m)} min`;
  }

  // "Chest 9 +3": working sets with the muscle as primary, then as secondary (strongest first).
  function setsList(k) {
    const rows =
        Object.entries(k.sets).sort((a, b) => (b[1].primary - a[1].primary) || (b[1].secondary - a[1].secondary));
    return `<ul class="musc-sets">${
        rows.map(
                ([m, n]) => `<li title="${
                    esc(`${m}: ${n.primary} sets as primary muscle, ${n.secondary} as secondary`)}"><span>${
                    esc(m)}</span>
        <b>${n.primary}</b>${n.secondary ? `<span class="muted">+${n.secondary}</span>` : ""}</li>`)
            .join("")}</ul>`;
  }

  // The figures, legend and numbers of a /muscles result (workout, template or period).
  function content(m, {planned = false, perMuscle = false} = {}) {
    const s = m.summary, c = m.cardio_summary;
    const hasStrength = m.strength && (m.strength.primary.length || m.strength.secondary.length);
    const figs = [
      hasStrength && figure(m.body.strength, "strength", m.strength),
      m.cardio && figure(m.body.cardio, "cardio", m.cardio),
    ].filter(Boolean);
    const nums = [
      m.workouts != null && ["Workouts", nf.format(m.workouts)],
      ["Exercises", nf.format(s.exercises)],
      ["Sets", nf.format(s.sets)],
      ["Reps", nf.format(s.reps)],
      ["Volume", kg(s.volume_kg), "Weight × reps; per-hand weights count both hands"],
      s.heaviest_kg != null && ["Heaviest", kg(s.heaviest_kg)],
      s.average_kg != null && ["Average", kg(s.average_kg), "Volume per rep"],
    ].filter(Boolean);
    const cardio = c && [
      c.distance_km && (c.distance_km < 1 ? `${nf.format(c.distance_km * 1000)} m` : `${nf.format(c.distance_km)} km`),
      c.minutes && mins(c.minutes), c.exercises.join(", ")
    ].filter(Boolean).join(" · ");
    if (!figs.length && !s.sets && !c) return "";
    return `${
        figs.length ? `<div class="musc-figs">${figs.join("")}</div>
        <div class="musc-legend"><span class="sw strong"></span>Primary <span class="sw light"></span>Secondary only</div>` :
                      ""}
      ${
        perMuscle && hasStrength ?
            `<h3 class="musc-h">Strength sets per muscle <span class="muted">(primary +secondary)</span></h3>${
                setsList(m.strength)}` :
            ""}
      ${
        s.sets || m.workouts ?
            `<dl class="musc-nums">${
                nums.map(([k, v, t]) => `<div${t ? ` title="${esc(t)}"` : ""}><dt>${k}</dt><dd>${v}</dd></div>`)
                    .join("")}</dl>
        <p class="muted small">${
                planned ? "As planned. " : ""}Strength sets only, warm-ups left out; Exercises counts all.</p>` :
            ""}
      ${cardio ? `<p class="musc-cardio"><b>Cardio</b> ${esc(cardio)}</p>` : ""}
      ${
        m.not_in_library ? `<p class="muted small">Not in the exercise library, so not drawn: ${
                               esc(m.not_in_library.join(", "))}</p>` :
                           ""}`;
  }

  async function fill(el) {
    const planned = el.hasAttribute("data-planned");
    let m;
    try {
      const r = await fetch(`${el.dataset.musc}/muscles`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      m = await r.json();
    } catch (e) {
      el.innerHTML = `<p class="muted small">Could not load the muscles worked: ${esc(e.message)}</p>`;
      return;
    }
    const html = content(m, {planned});
    if (!html) {
      el.remove();
      return;
    }
    el.innerHTML = `<details class="musc-box" open>
      <summary>${planned ? "Muscles this workout trains" : "Muscles worked"}</summary>${html}</details>`;
  }

  // The dashboard card: everything done in the selected range (from, to: "YYYY-MM-DD").
  let periodSeq = 0;
  async function period(from, to) {
    const el = $("#period-muscles");
    if (!el) return;
    const seq = ++periodSeq;
    try {
      const r = await fetch(`/body/period?start_date=${from}&end_date=${to}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const m = await r.json();
      if (seq !== periodSeq) return;  // a newer range was chosen meanwhile
      el.innerHTML = m.workouts ? content(m, {perMuscle: true}) : `<div class="empty">No workouts in this range.</div>`;
    } catch (e) {
      if (seq === periodSeq)
        el.innerHTML = `<p class="muted small">Could not load the muscles worked: ${esc(e.message)}</p>`;
    }
  }

  // Swap every figure to the other theme when the system's light/dark setting changes.
  dark.addEventListener("change", () => {
    for (const img of document.querySelectorAll("img[data-body-src]")) img.src = withTheme(img.dataset.bodySrc);
  });

  // ---------- exercise info dialog ----------

  // Exercise names in cards and the editor become buttons with data-ex="<name>".
  function nameButton(name, cls = "name") {
    return `<button type="button" class="${cls} ex-link" data-ex="${esc(name)}" title="About this exercise">${
        esc(name)}</button>`;
  }

  let dlg;
  function dialog() {
    if (dlg) return dlg;
    dlg = document.createElement("dialog");
    dlg.className = "ex-dialog";
    dlg.setAttribute("aria-labelledby", "ex-title");
    dlg.innerHTML = `<div class="ex-dlg-inner">
      <header class="plan-head"><div><h2 id="ex-title"></h2><div id="ex-sub" class="muted"></div></div>
        <div class="ex-head-btns"><button id="ex-variant-btn" class="btn sm" type="button" data-variant hidden title="Create an exercise of your own, copied from this one">Create variant…</button>
        <button id="ex-edit-btn" class="btn sm" type="button" data-edit hidden>Edit</button>
        <button class="icon-btn" type="button" data-close title="Close">✕</button></div></header>
      <div id="ex-body" class="ex-body"></div></div>`;
    document.body.appendChild(dlg);
    dlg.addEventListener("click", (e) => {
      if (e.target === dlg || e.target.closest("[data-close]")) dlg.close();
      const v = e.target.closest("[data-video]");
      if (v && cur) {
        cur.shown = +v.dataset.video;
        renderVideo();
      }
      if (e.target.closest("[data-vreport]") && cur) reportVideo();
      if (e.target.closest("[data-edit]") && cur) editExercise();
      if (e.target.closest("[data-variant]") && cur) variantForm();
    });
    dlg.addEventListener("close", () => {
      const v = $("#ex-video", dlg);
      if (v) v.pause();
    });
    return dlg;
  }

  let cur = null;  // the exercise shown: {e, shown: which of its media}

  // The video part: the video or GIF, a button per variant (Male, Female, Side view...: the files'
  // names) and "Report wrong video".
  function videoHtml() {
    const {e, shown} = cur;
    const media = (e.media || []).filter((m) => m.url), m = media[shown];
    if (!m) return "";
    return `<div class="ex-media">
      ${
        m.kind.startsWith("video") ?
            `<video id="ex-video" src="${esc(m.url)}" autoplay loop muted playsinline controls></video>` :
            `<img class="ex-gif" src="${esc(m.url)}" alt="How ${esc(e.name)} is done">`}
      <div class="ex-media-foot">
        ${
        media.length > 1 ? `<div class="seg" role="group" aria-label="Video">${
                               media
                                   .map(
                                       (x, i) => `<button type="button" class="btn sm" data-video="${
                                           i}" aria-pressed="${i === shown}">${esc(x.name)}</button>`)
                                   .join("")}</div>` :
                           "<span></span>"}
        <span class="ex-media-meta"><button type="button" class="link-btn" data-vreport title="This video shows another exercise">Report wrong video</button></span>
      </div></div>`;
  }

  function renderVideo() {
    const box = $("#ex-video-box", dlg);
    if (box) box.innerHTML = videoHtml();
  }

  // YouTube links: cards with the server's copy of the thumbnail (no request to Google until
  // clicked), opening YouTube in a new tab. Never embedded (no watch history, no cookies).
  function youtubeHtml(e) {
    const vids = e.youtube || [];
    if (!vids.length) return "";
    return `<div class="ex-yt">${
        vids.map(
                (v) => `<a class="ex-yt-card" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer"
        title="Opens YouTube in a new tab">
        <span class="ex-yt-thumb">${
                    v.thumb ? `<img src="${esc(v.thumb)}" alt="" width="160" height="90" loading="lazy">` :
                              ""}<span class="ex-yt-play" aria-hidden="true"></span></span>
        <span class="ex-yt-text"><span class="ex-yt-title">${esc(v.title || "YouTube video")}</span>
          <span class="muted">${v.author ? `${esc(v.author)} · ` : ""}Watch on YouTube ↗</span></span></a>`)
            .join("")}</div>`;
  }

  // A note under the video (the page's message bar is behind the dialog).
  function note(text, ok) {
    $("#ex-video-box", dlg)
        ?.insertAdjacentHTML("beforeend", `<p class="ex-note ${ok ? "muted" : "warn"}">${esc(text)}</p>`);
  }

  async function reportVideo() {
    const {e, shown} = cur;
    const comment = prompt(
        `Report the video for "${e.name}" as wrong?\n` +
            "Optional: what is wrong, or what it should show.",
        "");
    if (comment === null) return;
    try {
      const r = await fetch(`/exercises/${encodeURIComponent(e.name)}/video/report`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({url: e.media[shown].url, comment: comment.trim() || null})
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      note("Thanks: reported.", true);
      document.dispatchEvent(new CustomEvent("video-reported"));
    } catch (err) {
      note(`Could not report it: ${err.message}`, false);
    }
  }

  function historyHtml(h) {
    if (!h.sessions.length) return `<p class="muted">Not logged yet.</p>`;
    const one = (s) => {
      if (s.distanceKM != null || s.distanceM != null)
        return s.distanceKM != null ? `${nf.format(s.distanceKM)} km` : `${nf.format(s.distanceM)} m`;
      if (s.time && s.reps == null) return s.time.replace(/^00:/, "");
      if (s.weight != null) return `${nf.format(s.weight)} × ${s.reps ?? "?"}`;
      return `${s.reps ?? "?"}${s.extraWeight ? ` +${nf.format(s.extraWeight)}` : ""} reps`;
    };
    return `<ul class="ex-hist">${
        h.sessions
            .map((x) => {
              const work = x.sets.filter((s) => !s.warmup).map(one);
              const su = x.sets.map((s) => s.setup).filter(Boolean).pop();
              return `<li><span class="muted">${esc(fmtDate.format(new Date(x.start)))} · ${esc(x.workout)}${
                  su ? ` · ${esc(setupText(su))}` : ""}</span>
        <div>${esc(work.join(" · ") || "warm-up only")}</div></li>`;
            })
            .join("")}</ul>`;
  }

  // How to log it: per hand, per side, plates on a bar.
  function howHtml(e) {
    const t = [];
    // Held by time (a side plank): per side is the time, and there is no volume.
    const timed = (e.fields || []).includes("time") && !(e.fields || []).includes("reps");
    const side = timed ? "the time for one side" : "reps for one side";
    if (e.per_hand && e.per_side) t.push(`Log the weight of one dumbbell or kettlebell, and ${side}.`);
    else if (e.per_hand) t.push("Log the weight of one dumbbell or kettlebell.");
    else if (e.per_side) t.push(`Log ${side}.`);
    if (e.bar_kg != null)
      t.push(`Loaded with plates on a bar (usually ${nf.format(e.bar_kg)} kg): log the total, bar included.`);
    if (e.volume_factor > 1 && !timed) t.push(`Volume counts kg × reps × ${e.volume_factor}.`);
    return t.length ? `<p class="hint">${esc(t.join(" "))}</p>` : "";
  }

  // ---------- editing an exercise ----------

  const FIELD_LABEL = {
    type: "type",
    equipment: "equipment",
    primary_muscles: "primary muscles",
    secondary_muscles: "secondary muscles",
    fields: "logged values",
    per_side: "one side at a time",
    per_hand: "one in each hand",
    bar_kg: "usual bar",
    setup: "equipment setup",
    steps: "instructions",
    comment: "comment",
    note: "note",
    youtube: "YouTube links"
  };
  const LOG_LABEL = {
    weight: "Weight",
    reps: "Reps",
    extraWeight: "Added weight",
    bodyweight: "Bodyweight",
    time: "Time",
    distanceKM: "Distance (km)",
    distanceM: "Distance (m)",
    calories: "Calories",
    "time-per-500": "Time per 500 m",
    rpm: "RPM",
    heartRate: "Heart rate"
  };
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  let options = null;

  // "Create variant…": a new exercise of your own, copied from this one; then its edit form.
  function variantForm() {
    const d = dialog(), {e} = cur;
    $("#ex-edit-btn", d).hidden = $("#ex-variant-btn", d).hidden = true;
    $("#ex-body", d).innerHTML = `<form id="ex-variant-form" class="ex-form" novalidate>
      <p class="muted small">A new exercise of your own, copied from <b>${esc(e.name)}</b>: type, equipment, muscles,
        logged values, instructions, and per side / per hand. Change what differs in the next step.
        Your history of ${esc(e.name)} stays where it is.</p>
      <label class="field"><span>Name</span><input name="name" type="text" maxlength="120" autocomplete="off"
        placeholder="e.g. Offset ${esc(e.name)}"></label>
      <div class="ex-form-foot"><span id="ex-form-error" class="plan-error" role="alert"></span>
        <button type="button" class="btn" data-cancel>Cancel</button>
        <button type="submit" class="btn primary">Create and edit</button></div></form>`;
    const form = $("#ex-variant-form", d);
    form.name.focus();
    form.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-cancel]")) openExercise(e.name);
    });
    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const err = $("#ex-form-error", form), name = form.name.value.trim();
      if (!name) {
        err.textContent = "Give it a name.";
        return;
      }
      const btn = form.querySelector("[type=submit]");
      btn.disabled = true;
      try {
        const r = await fetch(
            `/exercises/${encodeURIComponent(e.id)}/variant`,
            {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name})});
        const res = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(res.error || `HTTP ${r.status}`);
        document.dispatchEvent(new CustomEvent("exercise-edited", {detail: res}));
        await openExercise(res.name);
        if (cur?.e.id === res.id) editExercise();
      } catch (x) {
        err.textContent = `Could not create it: ${x.message}`;
        btn.disabled = false;
      }
    });
  }

  async function deleteExercise(e) {
    if (!confirm(`Delete ${e.name}? This cannot be undone.`)) return;
    const err = $("#ex-form-error", dlg);
    try {
      const r = await fetch(`/exercises/${encodeURIComponent(e.id)}`, {method: "DELETE"});
      const res = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(res.error || `HTTP ${r.status}`);
      document.dispatchEvent(new CustomEvent("exercise-edited", {detail: res}));
      dlg.close();
    } catch (x) {
      if (err) err.textContent = `Could not delete it: ${x.message}`;
    }
  }

  async function editExercise() {
    const d = dialog(), {e} = cur;
    $("#ex-edit-btn", d).hidden = $("#ex-variant-btn", d).hidden = true;
    try {
      options = options || await (await fetch("/exercises/options")).json();
    } catch (err) {
      $("#ex-body",
        d).insertAdjacentHTML("afterbegin", `<p class="warn">Could not load the edit form: ${esc(err.message)}</p>`);
      return;
    }
    const ed = e.edited || {};
    // "Edited · reset" after a field's label: puts the original (or default) value back in the form.
    const reset = (f) => f in ed ?
        ` <span class="ex-edited">edited · <button type="button" class="link-btn" data-reset="${
            f}">reset</button></span>` :
        "";
    const sel = (f, values, label) => `<select name="${f}">${
        values
            .map(
                (v) => `<option value="${esc(v ?? "")}"${(e[f] ?? null) === v ? " selected" : ""}>${
                    esc(label(v))}</option>`)
            .join("")}</select>`;
    const role = (m) => e.primary_muscles.includes(m) ? "primary" : e.secondary_muscles.includes(m) ? "secondary" : "";
    const muscles = options.muscles
                        .map(
                            (m) => `<label class="ex-musc-pick"><span>${esc(m)}</span>
      <select data-muscle="${esc(m)}">${
                                    ["", "primary", "secondary"]
                                        .map(
                                            (r) => `<option value="${r}"${role(m) === r ? " selected" : ""}>${
                                                r ? cap(r) : "–"}</option>`)
                                        .join("")}</select></label>`)
                        .join("");
    const logged =
        options.fields
            .map(
                (f) => `<label class="check"><input type="checkbox" data-logfield="${f}"${
                    (e.fields || []).includes(f) ? " checked" : ""}><span>${esc(LOG_LABEL[f] || f)}</span></label>`)
            .join("");
    $("#ex-body", d).innerHTML = `<form id="ex-form" class="ex-form" novalidate>
      <p class="muted small">${
        e.custom ?
            "Your own exercise: reset puts a field back to how it was created." :
            "Your changes are kept apart from the original, and each one can be reset."} The name cannot be changed (your history uses it).</p>
      <div class="ex-form-row">
        <label class="field"><span>Type${reset("type")}</span>${sel("type", options.types, cap)}</label>
        <label class="field"><span>Equipment${reset("equipment")}</span>${
        sel("equipment", options.equipment, (v) => v ? cap(v) : "None")}</label>
      </div>
      <fieldset class="ex-fs"><legend>How it is logged and counted</legend>
        <label class="check"><input type="checkbox" name="per_side"${
        e.per_side ?
            " checked" :
            ""}><span>One side at a time <span class="muted">— reps are logged for one side; volume counts both sides</span>${
        reset("per_side")}</span></label>
        <label class="check"><input type="checkbox" name="per_hand"${
        e.per_hand ?
            " checked" :
            ""}><span>One dumbbell or kettlebell in each hand <span class="muted">— the weight is logged per hand; volume counts both</span>${
        reset("per_hand")}</span></label>
        <label class="field ex-bar"><span>Usual bar (kg)${
        reset("bar_kg")}</span><input name="bar_kg" type="number" min="0" max="100" step="0.5" value="${
        e.bar_kg ?? ""}" placeholder="No bar"></label>
        <p class="muted small ex-bar-help">For a bar loaded with plates on both sides (barbell, EZ bar, Smith machine): the app suggests this bar when it shows the plates per side, and you can pick another there. Empty: not loaded with plates.</p>
        ${
        SETUPS
            .map(
                (d, i) => `<label class="check"><input type="checkbox" name="setup_${d.k}"${
                    (e.setup || []).includes(d.k) ? " checked" : ""}><span>${d.check} <span class="muted">— ${
                    d.checkHelp}</span>${i === 0 ? reset("setup") : ""}</span></label>`)
            .join("")}
        <p class="muted small" id="ex-factor"></p>
      </fieldset>
      <fieldset class="ex-fs"><legend>Logged values${reset("fields")}</legend>
        <p class="muted small">What the app asks for when you log a set.</p>
        <div class="ex-logfields">${logged}</div>
      </fieldset>
      <fieldset class="ex-fs"><legend>Muscles${reset("primary_muscles")}${reset("secondary_muscles")}</legend>
        <div class="ex-musc-grid">${muscles}</div>
      </fieldset>
      <label class="field"><span>Instructions <span class="muted">(one step per line)</span>${reset("steps")}</span>
        <textarea name="steps" rows="6">${esc((e.steps || []).join("\n"))}</textarea></label>
      <label class="field"><span>Comment <span class="muted">(blank line between paragraphs)</span>${
        reset("comment")}</span>
        <textarea name="comment" rows="6">${esc(e.comment?.en || "")}</textarea></label>
      <label class="field"><span>My note <span class="muted">(only yours, shown first)</span></span>
        <textarea name="note" rows="3" placeholder="e.g. Seat on 4, use the narrow grip">${
        esc(e.note || "")}</textarea></label>
      <label class="field"><span>YouTube videos <span class="muted">(one link per line; shown as links, never embedded)</span></span>
        <textarea name="youtube" rows="2" placeholder="https://www.youtube.com/watch?v=…">${
        esc((e.youtube || []).map((v) => v.url).join("\n"))}</textarea></label>
      <div class="ex-form-foot"><span id="ex-form-error" class="plan-error" role="alert"></span>
        ${e.custom ? `<button type="button" class="btn danger ex-del" data-delete>Delete exercise</button>` : ""}
        <button type="button" class="btn" data-cancel>Cancel</button>
        <button type="submit" class="btn primary">Save</button></div>
    </form>`;
    const form = $("#ex-form", d);
    const factor = () => {
      const f = (form.per_side.checked ? 2 : 1) * (form.per_hand.checked ? 2 : 1);
      $("#ex-factor", form).textContent =
          f > 1 ? `Volume counts kg × reps × ${f}.` : "Volume counts kg × reps as logged.";
    };
    factor();
    form.addEventListener("change", (ev) => {
      // The usual bar follows the equipment unless set by hand.
      if (ev.target === form.equipment && !("bar_kg" in ed))
        form.bar_kg.value = form.equipment.value === "barbell" ? (/\bEZ\b/.test(e.name) ? 10 : 20) : "";
      factor();
    });
    form.addEventListener("click", (ev) => {
      if (ev.target.closest("[data-cancel]")) openExercise(e.name);
      if (ev.target.closest("[data-delete]")) deleteExercise(e);
      const r = ev.target.closest("[data-reset]");
      if (r) resetField(form, r.dataset.reset, ed[r.dataset.reset], e), factor();
    });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      saveExercise(form, e);
    });
    form.querySelector("select, input, textarea")?.focus();
  }

  // Puts the original (or default) value of a field back in the form (saved with Save).
  function resetField(form, f, v, e) {
    if (f === "primary_muscles" || f === "secondary_muscles") {
      const role = f === "primary_muscles" ? "primary" : "secondary";
      for (const s of form.querySelectorAll("[data-muscle]")) {
        if (s.value === role) s.value = "";
        if ((v || []).includes(s.dataset.muscle)) s.value = role;
      }
    } else if (f === "fields") {
      for (const c of form.querySelectorAll("[data-logfield]")) c.checked = (v || []).includes(c.dataset.logfield);
    } else if (f === "setup")
      for (const d of SETUPS) form[`setup_${d.k}`].checked = (v || []).includes(d.k);
    else if (form[f]?.type === "checkbox") form[f].checked = !!v;
    else if (form[f]) form[f].value = Array.isArray(v) ? v.join("\n") : v ?? "";
  }

  function formValues(form, e) {
    // The chosen values in their old order (the first primary muscle is the main one), new ones last.
    const keepOrder =
        (old, chosen) => [...old.filter((v) => chosen.includes(v)), ...chosen.filter((v) => !old.includes(v))];
    const muscles = (role) => keepOrder(
        e[`${role}_muscles`],
        [...form.querySelectorAll("[data-muscle]")].filter((s) => s.value === role).map((s) => s.dataset.muscle));
    return {
      type: form.type.value,
      equipment: form.equipment.value || null,
      per_side: form.per_side.checked,
      per_hand: form.per_hand.checked,
      bar_kg: form.bar_kg.value !== "" ? Number(form.bar_kg.value) : null,
      setup: SETUPS.filter((d) => form[`setup_${d.k}`].checked).map((d) => d.k),
      fields: keepOrder(
          e.fields || [],
          [...form.querySelectorAll("[data-logfield]")].filter((c) => c.checked).map((c) => c.dataset.logfield)),
      primary_muscles: muscles("primary"),
      secondary_muscles: muscles("secondary"),
      steps: form.steps.value.split("\n").map((l) => l.trim()).filter(Boolean),
      comment: form.comment.value.trim(),
      note: form.note.value.trim() || null,
      youtube: form.youtube.value.split("\n").map((l) => l.trim()).filter(Boolean),
    };
  }

  async function saveExercise(form, e) {
    const now = formValues(form, e);
    const was = {
      ...e,
      steps: e.steps || [],
      comment: (e.comment?.en || "").trim(),
      note: e.note || null,
      youtube: (e.youtube || []).map((v) => v.url)
    };
    const set = {};
    for (const [k, v] of Object.entries(now))
      if (JSON.stringify(v) !== JSON.stringify(was[k] ?? null)) set[k] = v;
    const err = $("#ex-form-error", form);
    if (!now.fields.length) {
      err.textContent = "Choose at least one logged value.";
      return;
    }
    if (!Object.keys(set).length) {
      openExercise(e.name);
      return;
    }
    const btn = form.querySelector("[type=submit]");
    btn.disabled = true;
    try {
      const r = await fetch(
          `/exercises/${encodeURIComponent(e.id)}`,
          {method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({set})});
      const res = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(res.error || `HTTP ${r.status}`);
      document.dispatchEvent(new CustomEvent("exercise-edited", {detail: res}));
      openExercise(e.name);
    } catch (x) {
      err.textContent = `Could not save: ${x.message}`;
      btn.disabled = false;
    }
  }

  async function openExercise(name) {
    const d = dialog();
    $("#ex-title", d).textContent = name;
    $("#ex-sub", d).textContent = "";
    $("#ex-edit-btn", d).hidden = $("#ex-variant-btn", d).hidden = true;
    $("#ex-body", d).innerHTML = `<p class="muted">Loading…</p>`;
    if (!d.open) d.showModal();
    let e, h;
    try {
      const [r1, r2] = await Promise.all([
        fetch(`/exercises/${encodeURIComponent(name)}`),
        fetch(`/exercises/history?name=${encodeURIComponent(name)}&limit=5`)
      ]);
      if (r1.status === 404) {
        $("#ex-body", d).innerHTML = `<p class="muted">This exercise is not in the exercise library.</p>`;
        return;
      }
      if (!r1.ok) throw new Error(`HTTP ${r1.status}`);
      e = await r1.json();
      h = r2.ok ? await r2.json() : {sessions: []};
    } catch (err) {
      $("#ex-body", d).innerHTML = `<p class="warn">Could not load the exercise: ${esc(err.message)}</p>`;
      return;
    }
    if ($("#ex-title", d).textContent !== name) return;  // another exercise was opened meanwhile
    $("#ex-edit-btn", d).hidden = $("#ex-variant-btn", d).hidden = false;
    const kindLabel = {strength: "Strength", cardio: "Cardio", mobility: "Mobility"}[e.type] || e.type;
    $("#ex-sub", d).textContent = [
      e.custom ? `Your exercise${e.variant_of ? `, a variant of ${e.variant_of}` : ""}` : "", kindLabel,
      e.equipment && e.equipment.replace(/_/g, " ")
    ].filter(Boolean).join(" · ");
    cur = {e, shown: 0};
    const video = `<div id="ex-video-box">${videoHtml()}</div>`;
    const drawn = e.type !== "mobility" && (e.primary_muscles.length || e.secondary_muscles.length);
    const rev = [...`${e.type}|${e.primary_muscles}|${e.secondary_muscles}`]
                    .reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7)
                    .toString(36);
    const url = `/exercises/${encodeURIComponent(e.name)}/body.svg?v=${rev}`;
    const muscles = `<div class="ex-muscles">
      ${
        drawn ? `<img class="ex-fig" data-body-src="${esc(url)}" src="${esc(withTheme(url))}" alt="Muscles worked: ${
                    esc(e.primary_muscles.join(", "))}" width="280" height="280">` :
                ""}
      <div>
        <h3>Primary</h3><p>${esc(e.primary_muscles.join(", ") || "–")}</p>
        ${e.secondary_muscles.length ? `<h3>Secondary</h3><p>${esc(e.secondary_muscles.join(", "))}</p>` : ""}
        ${
        drawn ? `<div class="musc-legend ${
                    e.type === "cardio" ?
                        "cardio" :
                        ""}"><span class="sw strong"></span>Primary <span class="sw light"></span>Secondary</div>` :
                ""}
        ${howHtml(e)}
      </div></div>`;
    const steps = (e.steps || []).map((s) => `<li>${esc(s)}</li>`).join("");
    const comment = e.comment?.en;
    const edited = Object.keys(e.edited || {});
    $("#ex-body", d).innerHTML = `${video}${youtubeHtml(e)}${muscles}
      ${
        e.note ?
            `<section class="ex-mynote"><h3 class="ex-h">My note</h3><p class="ex-text">${esc(e.note)}</p></section>` :
            ""}
      ${steps ? `<section><h3 class="ex-h">Instructions</h3><ol class="ex-steps">${steps}</ol></section>` : ""}
      ${comment ? `<section><h3 class="ex-h">Comment</h3><p class="ex-text">${esc(comment)}</p></section>` : ""}
      ${
        edited.length ?
            `<p class="muted small">Edited by you: ${esc(edited.map((f) => FIELD_LABEL[f] || f).join(", "))}.</p>` :
            ""}
      <section><h3 class="ex-h">Your recent sessions</h3>${historyHtml(h)}</section>`;
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-ex]");
    if (b) {
      e.preventDefault();
      openExercise(b.dataset.ex);
    }
  });

  // Fill summaries for cards added later (history paging, plan list reloads).
  new MutationObserver(() => watch()).observe(document.body, {childList: true, subtree: true});

  window.bodyFig = {placeholder, nameButton, open: openExercise, watch, period, themed: withTheme};
})();
