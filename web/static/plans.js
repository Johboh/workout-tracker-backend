"use strict";
/* "My workouts": the workouts the user has created (templates, /templates), as opposed to the
   history of workouts done. Lists them and edits them in a dialog; the phone app syncs the same
   templates. Uses app.js helpers: $, esc, kg, nf, clock, ago, showMessage. */

(() => {
  // Planned values a set can have (the template API's set fields), in display order.
  const FIELDS = [
    {k: "weight", label: "kg", int: false},
    {k: "extraWeight", label: "+kg", int: false, title: "Added weight"},
    {k: "reps", label: "Reps", int: true},
    {k: "distanceKM", label: "km", int: false},
    {k: "distanceM", label: "m", int: false},
    {k: "time", label: "Time", time: true, title: "m:ss or h:mm:ss"},
  ];
  const FIELD_KEYS = FIELDS.map((f) => f.k);
  const FLAGS = [
    {k: "warmup", label: "W-up", title: "Warm-up set"},
    {k: "max", label: "Max", title: "As many reps as possible"},
    {k: "fail", label: "Fail", title: "To failure"},
  ];
  const BLOCK_LABEL = {exercise: "Exercise", circuit: "Circuit", emom: "EMOM"};

  const P = {
    list: [],  // saved templates
    loaded: false,
    lib: null,  // exercise library, from /exercises
    libByName: new Map(),
    libLoading: null,
    history: null,  // /templates/from-history suggestions
    edit: null,     // working copy: {id, base_rev, name, note, blocks}, values as typed
    isNew: false,
    dirty: false,
    pick: null,  // where a picked exercise goes: {mode: "block"} | {mode: "add", b} | {mode: "swap", b, x}
  };

  // ---------- helpers ----------

  function uuid() {
    if (window.crypto?.randomUUID) return crypto.randomUUID();
    return "10000000-1000-4000-8000-100000000000".replace(
        /[018]/g, (c) => (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16));
  }
  function fold(s) { return String(s || "").normalize("NFD").replace(/[̀-ͯ'’]/g, "").toLowerCase(); }

  function timeToField(t) {  // "HH:MM:SS" -> "m:ss" / "h:mm:ss"
    if (!t) return "";
    const [h, m, s] = t.split(":").map(Number);
    return clock(h * 3600 + m * 60 + s);
  }
  function fieldToTime(v) {  // "90", "1:30", "1:02:03" -> "HH:MM:SS"; undefined if invalid
    v = v.trim();
    if (!/^\d+(:\d{1,2}){0,2}$/.test(v)) return undefined;
    const parts = v.split(":").map(Number);
    if (parts.slice(1).some((p) => p > 59)) return undefined;
    const sec = parts.reduce((a, b) => a * 60 + b, 0);
    if (!sec || sec >= 100 * 3600) return undefined;
    const p2 = (n) => String(n).padStart(2, "0");
    return `${p2(Math.floor(sec / 3600))}:${p2(Math.floor((sec % 3600) / 60))}:${p2(sec % 60)}`;
  }
  function numToField(v) { return v == null ? "" : String(v); }
  function fieldToNum(v, int) {  // "" -> null; invalid -> undefined
    v = v.trim().replace(",", ".");
    if (v === "") return null;
    if (!(int ? /^\d+$/ : /^\d+(\.\d+)?$/).test(v)) return undefined;
    return int ? parseInt(v, 10) : parseFloat(v);
  }

  // A planned set from the API -> the editable set (strings as typed).
  function setToEdit(s) {
    const e = {comment: s.comment || ""};
    for (const f of FIELDS) e[f.k] = f.time ? timeToField(s[f.k]) : numToField(s[f.k]);
    for (const f of FLAGS) e[f.k] = !!s[f.k];
    return e;
  }

  // A logged set -> a planned set: the values done, without the session's notes.
  function entryToSet(e) {
    const s = {};
    for (const k of FIELD_KEYS)
      if (e[k] != null && e[k] !== "") s[k] = e[k];
    for (const f of FLAGS)
      if (e[f.k]) s[f.k] = true;
    return s;
  }

  // A template from the API -> the editable copy (strings as typed).
  function toEdit(t) {
    return {
      id: t.id,
      base_rev: t.rev ?? null,
      name: t.name || "",
      note: t.note || "",
      fixed: !!t.fixed,
      blocks: (t.blocks || []).map((b) => ({
                                     type: b.type,
                                     rounds: b.rounds ? String(b.rounds) : "",
                                     interval: b.interval_seconds ? clock(b.interval_seconds) : "",
                                     exercises: b.exercises.map((x) => ({
                                                                  exercise: x.exercise,
                                                                  note: x.note || "",
                                                                  ...setupToEdit(x.setup),
                                                                  sets: x.sets.map(setToEdit),
                                                                })),
                                   })),
    };
  }

  // The editable copy -> a template for PUT, or {errors} with the keys of bad inputs.
  function fromEdit(ed) {
    const errors = [], bad = new Set();
    const name = ed.name.trim();
    if (!name) {
      errors.push("Give the workout a name.");
      bad.add("name");
    }
    if (!ed.blocks.length) errors.push("Add at least one exercise.");
    const blocks = ed.blocks.map((b, bi) => {
      const out = {type: b.type, exercises: []};
      if (b.type !== "exercise") {
        const r = fieldToNum(b.rounds, true);
        if (!r) {
          errors.push(`${BLOCK_LABEL[b.type]}: set the number of rounds.`);
          bad.add(`${bi}.rounds`);
        } else out.rounds = r;
        if (b.type === "emom") {
          const t = fieldToTime(b.interval);
          if (!t) {
            errors.push("EMOM: set the interval, e.g. 1:00.");
            bad.add(`${bi}.interval`);
          } else {
            const [h, m, s] = t.split(":").map(Number);
            out.interval_seconds = h * 3600 + m * 60 + s;
          }
        }
        if (!b.exercises.length) errors.push(`${BLOCK_LABEL[b.type]}: add an exercise to it, or remove it.`);
      }
      out.exercises = b.exercises.map((x, xi) => {
        const ex = {
          exercise: x.exercise,
          sets: x.sets.map((s, si) => {
            const set = {};
            for (const f of FIELDS) {
              const raw = s[f.k] || "";
              if (!raw.trim()) continue;
              const v = f.time ? fieldToTime(raw) : fieldToNum(raw, f.int);
              if (v === undefined) bad.add(`${bi}.${xi}.${si}.${f.k}`);
              else if (v !== null) set[f.k] = v;
            }
            for (const f of FLAGS)
              if (s[f.k]) set[f.k] = true;
            if (s.comment.trim()) set.comment = s.comment.trim();
            return set;
          })
        };
        if (x.note.trim()) ex.note = x.note.trim();
        for (const d of SETUPS) {  // the bench notch, the rower's damper
          if (!(x[d.k] || "").trim()) continue;
          const n = fieldToNum(x[d.k], true);
          if (n == null || n < d.min || n > d.max) {
            bad.add(`${bi}.${xi}.${d.k}`);
            errors.push(`${x.exercise}: the ${d.label.toLowerCase()} is a whole number from ${d.min} to ${d.max}.`);
          } else ex.setup = {...ex.setup, [d.k]: n};
        }
        return ex;
      });
      return out;
    });
    if ([...bad].some((k) => k.split(".").length === 4)) errors.push("Fix the values marked in red (time as m:ss).");
    if (errors.length) return {errors, bad};
    const t = {name, blocks, fixed: !!ed.fixed};
    if (ed.note.trim()) t.note = ed.note.trim();
    if (ed.base_rev != null) t.base_rev = ed.base_rev;
    return {template: t};
  }

  function info(name) { return P.libByName.get(name); }

  // Inputs shown for an exercise: what it records (from the library) plus anything already set.
  function fieldsFor(x) {
    const lib = info(x.exercise);
    const keys = new Set(lib ? lib.fields.filter((k) => FIELD_KEYS.includes(k)) : []);
    for (const s of x.sets)
      for (const k of FIELD_KEYS)
        if (s[k]) keys.add(k);
    if (!keys.size)
      for (const k of lib ? ["reps"] : ["weight", "reps"]) keys.add(k);
    return FIELDS.filter((f) => keys.has(f.k));
  }

  function emptySet() {
    const s = {comment: ""};
    for (const f of FIELDS) s[f.k] = "";
    for (const f of FLAGS) s[f.k] = false;
    return s;
  }
  function copySet(s) { return {...s, comment: "", warmup: false}; }

  // ---------- summaries (cards) ----------

  function setText(s) {
    if (FIELD_KEYS.every((k) => s[k] == null) && !s.max) return "–";
    let t;
    if (s.distanceKM != null || s.distanceM != null) {
      const d = s.distanceKM != null ? dist(s.distanceKM) : `${nf.format(s.distanceM)} m`;
      t = s.weight != null ? `${kg(s.weight)} × ${d}` : d;
      if (s.time) t += ` in ${timeToField(s.time)}`;
    } else if (s.time && s.reps == null) {
      t = timeToField(s.time) + (s.extraWeight ? ` +${kg(s.extraWeight)}` : "") +
          (s.weight != null ? ` @ ${kg(s.weight)}` : "");
    } else {
      const reps = s.max ? (s.reps != null ? `${s.reps}+` : "max") : (s.reps ?? "?");
      t = `${reps}` + (s.weight != null ? ` @ ${kg(s.weight)}` : "") + (s.extraWeight ? ` +${kg(s.extraWeight)}` : "");
      if (s.weight == null && !s.extraWeight) t += " reps";
    }
    if (s.fail) t += " to failure";
    return t;
  }
  function setsText(sets) {
    const work = sets.filter((s) => !s.warmup), warm = sets.filter((s) => s.warmup);
    const runs = [];
    for (const s of work) {
      const t = setText(s), last = runs[runs.length - 1];
      if (last && last.t === t) last.n++;
      else runs.push({t, n: 1});
    }
    const main = runs.map(({t, n}) => (n > 1 ? `${n} × ${t}` : t)).join(" · ");
    return {main, warm: warm.length ? `Warm-up: ${warm.map(setText).join(", ")}` : ""};
  }

  function planCard(t) {
    const nEx = t.blocks.reduce((a, b) => a + b.exercises.length, 0);
    const nSets =
        t.blocks.reduce((a, b) => a + b.exercises.reduce((c, x) => c + x.sets.filter((s) => !s.warmup).length, 0), 0);
    const chips = [
      `${nEx} exercise${nEx === 1 ? "" : "s"}`, `${nSets} set${nSets === 1 ? "" : "s"}`, t.fixed && "Fixed values"
    ].filter(Boolean);
    const when = t.last_done ?
        `Last done ${fmtShortY.format(new Date(t.last_done))}${t.fixed ? "" : ": values from that session"}` :
        `Changed ${ago(new Date(t.updated_at))}`;
    const blocks =
        t.blocks
            .map((b) => {
              if (b.type === "exercise") {
                const x = b.exercises[0], st = setsText(x.sets);
                return `<div class="ex">${bodyFig.nameButton(x.exercise)}` +
                    (st.main ? `<div class="sets">${esc(st.main)}</div>` : "") +
                    (st.warm ? `<div class="warm">${esc(st.warm)}</div>` : "") +
                    SETUPS.filter((d) => x.setup?.[d.k] != null)
                        .map((d) => `<div class="setup">${d.label} ${esc(x.setup[d.k])}</div>`)
                        .join("") +
                    (x.note ? `<div class="note">${esc(x.note)}</div>` : "") + `</div>`;
              }
              const head = [
                `${b.rounds} round${b.rounds === 1 ? "" : "s"}`,
                b.type === "emom" && `every ${clock(b.interval_seconds)}`
              ].filter(Boolean);
              const rows =
                  b.exercises
                      .map((x) => {
                        const texts = x.sets.map(setText), same = texts.every((v) => v === texts[0]);
                        const text = same ? `${texts[0]}${texts.length > 1 ? ", each round" : ""}` :
                                            texts.map((v, i) => `R${i + 1} ${v}`).join(" · ");
                        return `<li>${bodyFig.nameButton(x.exercise)}<div class="sets">${esc(text)}</div></li>`;
                      })
                      .join("");
              return `<div class="ex circuit"><span class="name">${esc(BLOCK_LABEL[b.type])}</span>
        ${head.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}<ol>${rows}</ol></div>`;
            })
            .join("");
    return `<article class="workout plan" id="plan-${esc(t.id)}">
      <div class="plan-card-head"><h3>${esc(t.name)}</h3>
        <span class="plan-actions">
          <button class="btn sm" type="button" data-plan-edit="${esc(t.id)}">Edit</button>
          <button class="btn sm" type="button" data-plan-copy="${esc(t.id)}" title="Make a copy to change">Copy</button>
        </span></div>
      <div class="when">${esc(when)}${
        t.can_undo ? ` · <button class="link-btn" type="button" data-plan-undo="${
                         esc(t.id)}" title="Go back to the values before that workout">Undo</button>` :
                     ""}</div>
      <div class="chips">${chips.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}</div>
      ${t.note ? `<div class="comment">${esc(t.note)}</div>` : ""}
      ${blocks}${bodyFig.placeholder(`/templates/${encodeURIComponent(t.id)}`, true)}</article>`;
  }

  function renderList() {
    const el = $("#plans");
    if (!P.list.length) {
      el.innerHTML = `<div class="empty plans-empty">No workouts yet. Create one with <b>New workout</b>,
        use <b>Save as my workout</b> on a workout in the history, or ask the chat to make one.</div>`;
      return;
    }
    el.innerHTML = P.list.map(planCard).join("");
  }

  async function reload() {
    try {
      const r = await fetch("/templates");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      P.list = (await r.json()).templates;
      P.loaded = true;
      renderList();
    } catch (e) {
      $("#plans").innerHTML = `<div class="empty">Could not load your workouts: ${esc(e.message)}</div>`;
    }
  }

  // ---------- library ----------

  function loadLibrary() {
    if (!P.libLoading) {
      P.libLoading = fetch("/exercises")
                         .then((r) => r.json())
                         .then((j) => {
                           P.lib = j.exercises;
                           P.libByName = new Map(P.lib.map((e) => [e.name, e]));
                           for (const e of P.lib)
                             e._q = fold(`${e.name} ${e.aliases.join(" ")} ${e.equipment || ""} ${
                                 e.primary_muscles.join(" ")} ${e.categories.join(" ")}`);
                         })
                         .catch((e) => {
                           P.libLoading = null;
                           throw e;
                         });
    }
    return P.libLoading;
  }
  // An exercise edited in its info dialog: load the library again when it is next needed.
  document.addEventListener("exercise-edited", () => {
    if (P.lib) P.libLoading = null;
  });

  function search(q, type) {
    const words = fold(q).split(/\s+/).filter(Boolean);
    let list = P.lib.filter((e) => (!type || e.type === type) && words.every((w) => e._q.includes(w)));
    const score = (e) => {
      const n = fold(e.name), w = words.join(" ");
      return (w && n === w             ? 0 :
                  w && n.startsWith(w) ? 1 :
                  w && n.includes(w)   ? 2 :
                                         3) *
          1e6 -
          (e.logged_workouts || 0);
    };
    list = list.map((e) => [score(e), e])
               .sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name))
               .map((x) => x[1]);
    return list.slice(0, 50);
  }

  // ---------- editor ----------

  function blocksHtml() {
    const ed = P.edit;
    if (!ed.blocks.length) return `<p class="muted plan-none">No exercises yet. Add one below.</p>`;
    return ed.blocks
        .map((b, bi) => {
          const tools = `<span class="block-tools">
        <button class="icon-btn sm" type="button" data-act="up" data-b="${bi}" title="Move up" ${
              bi ? "" : "disabled"}>↑</button>
        <button class="icon-btn sm" type="button" data-act="down" data-b="${bi}" title="Move down" ${
              bi < ed.blocks.length - 1 ? "" : "disabled"}>↓</button>
        <button class="icon-btn sm" type="button" data-act="rm-block" data-b="${bi}" title="Remove">✕</button></span>`;
          if (b.type === "exercise") {
            return `<div class="pblock">${exerciseHtml(b, bi, 0, tools)}</div>`;
          }
          const head = `<div class="pblock-head">
        <span class="pblock-kind">${BLOCK_LABEL[b.type]}</span>
        <label class="inline">Rounds <input class="num" data-b="${bi}" data-k="rounds" value="${
              esc(b.rounds)}" inputmode="numeric" size="3"></label>
        ${
              b.type === "emom" ?
                  `<label class="inline">Every <input class="num" data-b="${bi}" data-k="interval" value="${
                      esc(b.interval)}" placeholder="1:00" size="5"></label>` :
                  ""}
        ${tools}</div>
        <p class="muted small">${
              b.type === "emom" ? "Each round, start a set of every exercise on the clock." :
                                  "Do the exercises back to back, then repeat."} One set per exercise and round.</p>`;
          const xs = b.exercises
                         .map(
                             (x, xi) => exerciseHtml(
                                 b, bi, xi,
                                 `<span class="block-tools">
        <button class="icon-btn sm" type="button" data-act="rm-ex" data-b="${bi}" data-x="${xi}" title="Remove from ${
                                     BLOCK_LABEL[b.type]}">✕</button></span>`))
                         .join("");
          return `<div class="pblock group">${head}${xs}
        <button class="btn sm" type="button" data-act="add-ex" data-b="${bi}">＋ Exercise in ${
              BLOCK_LABEL[b.type]}</button></div>`;
        })
        .join("");
  }

  function exerciseHtml(b, bi, xi, tools) {
    const x = b.exercises[xi], lib = info(x.exercise), fields = fieldsFor(x);
    const round = b.type !== "exercise";
    const vid = lib?.media?.[0];
    const hints = [
      lib && (lib.per_hand || lib.per_side) &&
          `<span class="hint" title="${esc([
            lib.per_hand && "Enter the weight of one dumbbell or kettlebell", lib.per_side && "reps for one side"
          ].filter(Boolean).join(", "))}">${
                  [lib.per_hand && "per hand", lib.per_side && "per side"].filter(Boolean).join(" / ")}</span>`,
      lib?.bar_kg != null &&
          `<span class="hint" title="Loaded with plates on both sides, usually a ${
              lib.bar_kg} kg bar: enter the total weight, bar included">bar ~${lib.bar_kg} kg</span>`,
      vid &&
          `<a href="${esc(vid.url)}" target="_blank" rel="noopener" class="hint">▶ ${
              vid.kind.startsWith("video") ? "video" : "demo"}</a>`,
      !lib && P.lib && `<span class="warn">not in the exercise library</span>`,
    ].filter(Boolean).join(" · ");
    const head = `<div class="pex-head"><div class="pex-name">
        ${lib ? bodyFig.nameButton(x.exercise, "pex-title") : `<b>${esc(x.exercise)}</b>`}
        <button class="link-btn" type="button" data-act="swap" data-b="${bi}" data-x="${xi}">change</button>
        <div class="pex-hints">${hints}</div></div>${tools}</div>`;
    const th = `<tr><th>${round ? "Round" : "Set"}</th>${
        fields.map((f) => `<th title="${esc(f.title || "")}">${f.label}</th>`).join("")}
      ${FLAGS.map((f) => `<th class="flag" title="${f.title}">${f.label}</th>`).join("")}<th>Comment</th>${
        round ? "" : "<th></th>"}</tr>`;
    const rows =
        x.sets
            .map((s, si) => {
              const key = `data-b="${bi}" data-x="${xi}" data-s="${si}"`;
              return `<tr><td class="setno">${round ? `R${si + 1}` : si + 1}</td>
        ${
                  fields
                      .map(
                          (f) => `<td><input class="num" ${key} data-k="${f.k}" value="${esc(s[f.k])}"
          inputmode="${
                              f.time    ? "text" :
                                  f.int ? "numeric" :
                                          "decimal"}" placeholder="${f.time ? "m:ss" : "–"}" aria-label="${
                              esc(f.title || f.label)}"></td>`)
                      .join("")}
        ${
                  FLAGS
                      .map(
                          (f) => `<td class="flag"><input type="checkbox" ${key} data-k="${f.k}" ${
                              s[f.k] ? "checked" : ""} aria-label="${f.title}"></td>`)
                      .join("")}
        <td><input class="cmt" ${key} data-k="comment" value="${esc(s.comment)}" aria-label="Set comment"></td>
        ${
                  round ? "" :
                          `<td><button class="icon-btn sm" type="button" data-act="rm-set" ${key} title="Remove set" ${
                              x.sets.length > 1 ? "" : "disabled"}>−</button></td>`}</tr>`;
            })
            .join("");
    return `<div class="pex">${head}
      <div class="table-wrap sets-wrap"><table class="sets-table">${th}${rows}</table></div>
      <div class="pex-foot">
        ${
        round ? (x.sets.length > 1 ? `<button class="btn sm" type="button" data-act="same" data-b="${bi}" data-x="${
                                         xi}" title="Copy round 1 to every round">Same every round</button>` :
                                     "") :
                `<button class="btn sm" type="button" data-act="add-set" data-b="${bi}" data-x="${xi}">＋ Set</button>`}
        ${
        SETUPS.filter((d) => lib?.setup?.includes(d.k) || x[d.k])
            .map(
                (d) => `<label class="inline" title="${d.help}">${d.label}
          <input class="num" data-b="${bi}" data-x="${xi}" data-k="${d.k}" value="${
                    esc(x[d.k] || "")}" inputmode="numeric" size="3" placeholder="–"></label>`)
            .join("")}
        <input class="xnote" data-b="${bi}" data-x="${xi}" data-k="note" value="${
        esc(x.note)}" placeholder="Note for this exercise (optional)" aria-label="Exercise note">
      </div></div>`;
  }

  function renderEditor() { $("#plan-blocks").innerHTML = blocksHtml(); }

  function markBad(bad) {
    for (const el of $("#plan-form").querySelectorAll(".bad")) el.classList.remove("bad");
    $("#plan-name").classList.toggle("bad", bad.has("name"));
    for (const k of bad) {
      const [b, x, s, f] = k.split(".");
      let sel;
      if (x === "rounds" || x === "interval") sel = `[data-b="${b}"][data-k="${x}"]`;
      else if (SETUPS.some((d) => d.k === s)) sel = `[data-b="${b}"][data-x="${x}"][data-k="${s}"]`;
      else if (f) sel = `[data-b="${b}"][data-x="${x}"][data-s="${s}"][data-k="${f}"]`;
      if (sel) $("#plan-blocks").querySelector(sel)?.classList.add("bad");
    }
  }

  function setError(text) { $("#plan-error").textContent = text || ""; }

  function resizeRounds(b) {
    const n = fieldToNum(b.rounds, true);
    if (!n || n > 50) return;
    for (const x of b.exercises) {
      while (x.sets.length < n) x.sets.push(x.sets.length ? copySet(x.sets[x.sets.length - 1]) : emptySet());
      x.sets.length = n;
    }
  }

  function addBlock(type) {
    if (type === "exercise") return openPicker({mode: "block"});
    P.edit.blocks.push({type, rounds: "3", interval: type === "emom" ? "1:00" : "", exercises: []});
    P.dirty = true;
    renderEditor();
    openPicker({mode: "add", b: P.edit.blocks.length - 1});
  }

  // Picking an exercise done before offers to start from the sets of the last time it was done
  // (in any workout), or empty; never done: empty.
  async function picked(name) {
    if (P.pick.mode === "swap" || !info(name)?.logged_workouts) return addPicked(name, null);
    let last = null;
    try {
      last =
          (await (await fetch(`/exercises/history?name=${encodeURIComponent(name)}&limit=1`)).json()).sessions?.[0] ||
          null;
    } catch { /* offer empty only */
    }
    if (!last || !P.pick) return P.pick && addPicked(name, null);
    const sets = last.sets.map(entryToSet), st = setsText(sets);
    const su = last.sets.map((e) => e.setup).filter(Boolean).pop();
    P.choice = {name, sets, setup: setupToEdit(su)};
    $("#picker-list").innerHTML = `<li class="pick-choice">
      <div><b>${esc(name)}</b>: last done ${esc(fmtShortY.format(new Date(last.start)))} in ${esc(last.workout)}</div>
      <div class="sets">${esc([st.main, st.warm].filter(Boolean).join(" · ")) || "–"}</div>
      <div class="choice-btns">
        <button class="btn sm primary" type="button" data-choice="last">Use these sets</button>
        <button class="btn sm" type="button" data-choice="empty">Start empty</button>
      </div></li>`;
    $("#picker-list [data-choice=last]").focus();
  }

  // The equipment as it was set up last time (the bench notch, the damper), also when starting empty.
  function lastSetup(name) { return P.choice?.name === name ? P.choice.setup : setupToEdit(null); }

  // sets: planned sets to start from (API shape), or null for empty ones.
  function addPicked(name, sets) {
    const pick = P.pick, ed = P.edit;
    if (pick.mode === "block") {
      const start = sets?.length ? sets.map(setToEdit) : [emptySet(), emptySet(), emptySet()];
      ed.blocks.push({
        type: "exercise",
        rounds: "",
        interval: "",
        exercises: [{exercise: name, note: "", ...lastSetup(name), sets: start}]
      });
    } else if (pick.mode === "add") {  // a circuit/EMOM: one set per round, warm-ups left out
      const b = ed.blocks[pick.b], n = fieldToNum(b.rounds, true) || 1;
      const work = (sets || []).filter((s) => !s.warmup).map(setToEdit);
      b.exercises.push({
        exercise: name,
        note: "",
        ...lastSetup(name),
        sets: Array.from({length: n}, (_, i) => work.length ? {...work[Math.min(i, work.length - 1)]} : emptySet())
      });
    } else if (pick.mode === "swap") {
      ed.blocks[pick.b].exercises[pick.x].exercise = name;
      Object.assign(ed.blocks[pick.b].exercises[pick.x], setupToEdit(null));  // set for the old exercise
    }
    P.dirty = true;
    closePicker();
    renderEditor();
    const last = pick.mode === "block" ? ed.blocks.length - 1 : pick.b;
    $("#plan-blocks").children[last]?.scrollIntoView({block: "nearest"});
  }

  async function openPicker(pick) {
    P.pick = pick;
    const b = pick.b != null ? P.edit.blocks[pick.b] : null;
    $("#picker-for").textContent = pick.mode === "swap" ? `Replace ${b.exercises[pick.x].exercise} with:` :
        pick.mode === "add" ? `Add to the ${BLOCK_LABEL[b.type]} (block ${pick.b + 1}):` :
                              "Add an exercise:";
    $("#picker").hidden = false;
    $("#picker-q").value = "";
    $("#picker-list").innerHTML = `<li class="muted">Loading exercises…</li>`;
    $("#picker").scrollIntoView({block: "nearest"});
    $("#picker-q").focus();
    try {
      await loadLibrary();
    } catch (e) {
      $("#picker-list").innerHTML = `<li class="warn">Could not load exercises: ${esc(e.message)}</li>`;
      return;
    }
    renderPicker();
    renderEditor();  // library hints
  }
  function closePicker() {
    $("#picker").hidden = true;
    P.pick = null;
  }

  function renderPicker() {
    if (!P.lib) return;
    const list = search($("#picker-q").value, $("#picker-type").value);
    $("#picker-list").innerHTML = list.length ?
        list.map(
                (e) => `<li><button type="button" class="pick" data-pick="${esc(e.name)}">
        <b>${esc(e.name)}</b>
        <small>${
                    esc([
                      e.type !== "strength" && e.type, e.equipment, e.primary_muscles.slice(0, 3).join(", "),
                      e.logged_workouts ? `done ${e.logged_workouts}×` : ""
                    ].filter(Boolean)
                            .join(" · "))}</small></button></li>`)
            .join("") :
        `<li class="muted">No exercise matches.</li>`;
  }

  async function sources() {
    if (!P.history) {
      try {
        P.history = (await (await fetch("/templates/from-history")).json()).templates;
      } catch {
        P.history = [];
      }
    }
    const sel = $("#plan-from");
    sel.innerHTML = `<option value="">Empty workout</option>` +
        (P.list.length ?
             `<optgroup label="Copy one of my workouts">${
                 P.list.map((t) => `<option value="t:${esc(t.id)}">${esc(t.name)}</option>`).join("")}</optgroup>` :
             "") +
        (P.history.length ?
             `<optgroup label="From history (latest time done)">${
                 P.history.map((h, i) => `<option value="h:${i}">${esc(h.name)} (${esc(h.from_date)})</option>`)
                     .join("")}</optgroup>` :
             "");
  }

  function fillFrom(t, name) {
    const id = P.edit.id;
    P.edit = toEdit({...t, rev: null});
    P.edit.id = id;
    P.edit.name = name;
    $("#plan-name").value = name;
    $("#plan-note").value = P.edit.note;
    P.dirty = true;
    renderEditor();
  }

  async function openEditor(t, {copy = false, fromName = null} = {}) {
    P.isNew = !t || copy;
    P.edit = t ? toEdit(t) : {id: null, base_rev: null, name: "", note: "", fixed: false, blocks: []};
    if (P.isNew) {
      P.edit.id = uuid();
      P.edit.base_rev = null;
    }
    if (copy) P.edit.name = `${t.name} (copy)`;
    if (fromName) P.edit.name = fromName;
    P.dirty = !!(copy || fromName);
    $("#plan-title").textContent = P.isNew ? "New workout" : "Edit workout";
    $("#plan-name").value = P.edit.name;
    $("#plan-note").value = P.edit.note;
    $("#plan-fixed").checked = P.edit.fixed;
    $("#plan-start").hidden = !(P.isNew && !t);
    $("#plan-delete").hidden = P.isNew;
    $("#plan-save").disabled = false;
    setError("");
    closePicker();
    markBad(new Set());
    renderEditor();
    $("#plan-dialog").showModal();
    if (!t) $("#plan-name").focus();
    if (P.isNew && !t) sources();
    loadLibrary().then(renderEditor).catch(() => {});
  }

  function closeEditor(force) {
    if (!force && P.dirty && !confirm("Discard your changes to this workout?")) return;
    P.dirty = false;
    $("#plan-dialog").close();
  }

  async function save() {
    const r = fromEdit(P.edit);
    markBad(r.errors ? r.bad : new Set());
    if (r.errors) {
      setError(r.errors[0]);
      return;
    }
    await put(r.template);
  }

  async function put(t) {
    const btn = $("#plan-save");
    btn.disabled = true;
    setError("");
    try {
      const res = await fetch(`/templates/${encodeURIComponent(P.edit.id)}`, {
        method: "PUT",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(t),
      });
      const j = await res.json().catch(() => ({}));
      if (res.status === 409) {
        btn.disabled = false;
        if (confirm(
                "This workout was changed somewhere else (in the app?) since you opened it. Overwrite that change with yours?")) {
          delete t.base_rev;
          return put(t);
        }
        return;
      }
      if (!res.ok) {
        const d =
            Array.isArray(j.detail) ? j.detail.map((x) => `${x.loc.slice(1).join(".")}: ${x.msg}`).join("; ") : j.error;
        throw new Error(d || `HTTP ${res.status}`);
      }
      P.dirty = false;
      $("#plan-dialog").close();
      await reload();
      showMessage(`Saved “${j.name}”.`, true);
      flash(j.id);
    } catch (e) {
      setError(`Could not save: ${e.message}`);
    } finally {
      btn.disabled = false;
    }
  }

  async function remove() {
    if (!confirm(`Delete “${P.edit.name}”? It also disappears from the app.`)) return;
    const res = await fetch(`/templates/${encodeURIComponent(P.edit.id)}`, {method: "DELETE"});
    if (!res.ok) {
      setError(`Could not delete: HTTP ${res.status}`);
      return;
    }
    P.dirty = false;
    $("#plan-dialog").close();
    await reload();
    showMessage(`Deleted “${P.edit.name}”.`, true);
  }

  async function undo(t) {
    if (!confirm(`Undo the last update of “${
            t.name}”? It goes back to the values from before your last session of it (the history is not changed).`))
      return;
    const res = await fetch(`/templates/${encodeURIComponent(t.id)}/undo`, {method: "POST"});
    const j = await res.json().catch(() => ({}));
    if (!res.ok) {
      showMessage(`Could not undo: ${j.error || `HTTP ${res.status}`}`, false);
      return;
    }
    await reload();
    showMessage(`“${t.name}” is back to how it was before your last session.`, true);
    flash(t.id);
  }

  function flash(id) {
    const el = document.getElementById(`plan-${id}`);
    if (!el) return;
    el.scrollIntoView({behavior: "smooth", block: "nearest"});
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1600);
  }

  // A past workout from the history -> a new template, opened in the editor.
  async function fromWorkout(start) {
    try {
      const r = await fetch(`/templates/from-history?start=${encodeURIComponent(start)}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const h = (await r.json()).templates[0];
      openEditor({name: h.name, blocks: h.blocks}, {fromName: h.name});
    } catch (e) {
      showMessage(`Could not copy that workout: ${e.message}`, false);
    }
  }

  // ---------- events ----------

  function onInput(e) {
    const el = e.target, ed = P.edit;
    if (!ed) return;
    if (el.id === "plan-name") {
      ed.name = el.value;
      P.dirty = true;
      return;
    }
    if (el.id === "plan-note") {
      ed.note = el.value;
      P.dirty = true;
      return;
    }
    if (el.id === "plan-fixed") {
      ed.fixed = el.checked;
      P.dirty = true;
      return;
    }
    if (el.id === "picker-q" || el.id === "picker-type") {
      renderPicker();
      return;
    }
    const {b, x, s, k} = el.dataset;
    if (b == null || !k) return;
    const block = ed.blocks[+b];
    if (s != null) block.exercises[+x].sets[+s][k] = el.type === "checkbox" ? el.checked : el.value;
    else if (x != null) block.exercises[+x][k] = el.value;
    else block[k] = el.value;
    el.classList.remove("bad");
    P.dirty = true;
  }

  function onClick(e) {
    const pick = e.target.closest("[data-pick]");
    if (pick) return picked(pick.dataset.pick);
    const choice = e.target.closest("[data-choice]");
    if (choice && P.choice) return addPicked(P.choice.name, choice.dataset.choice === "last" ? P.choice.sets : null);
    const add = e.target.closest("[data-add]");
    if (add) return addBlock(add.dataset.add);
    const btn = e.target.closest("[data-act]");
    if (!btn) return;
    const ed = P.edit, bi = +btn.dataset.b, xi = +btn.dataset.x, si = +btn.dataset.s;
    const block = ed.blocks[bi];
    switch (btn.dataset.act) {
      case "up":
        [ed.blocks[bi - 1], ed.blocks[bi]] = [ed.blocks[bi], ed.blocks[bi - 1]];
        break;
      case "down":
        [ed.blocks[bi + 1], ed.blocks[bi]] = [ed.blocks[bi], ed.blocks[bi + 1]];
        break;
      case "rm-block":
        ed.blocks.splice(bi, 1);
        break;
      case "rm-ex":
        block.exercises.splice(xi, 1);
        break;
      case "rm-set":
        block.exercises[xi].sets.splice(si, 1);
        break;
      case "add-set": {
        const sets = block.exercises[xi].sets;
        sets.push(sets.length ? copySet(sets[sets.length - 1]) : emptySet());
        break;
      }
      case "same": {
        const sets = block.exercises[xi].sets;
        for (let i = 1; i < sets.length; i++) sets[i] = {...sets[0]};
        break;
      }
      case "add-ex":
        return openPicker({mode: "add", b: bi});
      case "swap":
        return openPicker({mode: "swap", b: bi, x: xi});
      default:
        return;
    }
    P.dirty = true;
    closePicker();
    renderEditor();
  }

  function init() {
    const form = $("#plan-form");
    form.addEventListener("input", onInput);
    form.addEventListener("change", (e) => {
      const {b, k} = e.target.dataset;
      if (k === "rounds" && b != null) {
        resizeRounds(P.edit.blocks[+b]);
        renderEditor();
      }
    });
    form.addEventListener("click", onClick);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      save();
    });
    form.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.target.tagName === "TEXTAREA" || e.target.tagName === "BUTTON") return;
      e.preventDefault();  // no accidental save while typing
      if (e.target.id === "picker-q") $("#picker-list .pick")?.click();
    });
    $("#plan-close").onclick = () => closeEditor();
    $("#plan-cancel").onclick = () => closeEditor();
    $("#plan-delete").onclick = remove;
    $("#picker-close").onclick = closePicker;
    $("#plan-dialog").addEventListener("cancel", (e) => {  // Esc
      e.preventDefault();
      if (!$("#picker").hidden) closePicker();
      else closeEditor();
    });
    $("#plan-from").onchange = (e) => {
      const v = e.target.value;
      if (!v) return;
      if (P.edit.blocks.length && !confirm("Replace the exercises you have added?")) {
        e.target.value = "";
        return;
      }
      const name = $("#plan-name").value.trim();
      if (v.startsWith("t:")) {
        const t = P.list.find((x) => x.id === v.slice(2));
        fillFrom(t, name || `${t.name} (copy)`);
      } else {
        const h = P.history[+v.slice(2)];
        fillFrom(h, name || h.name);
      }
    };
    $("#plan-new-btn").onclick = () => openEditor(null);
    $("#plans").addEventListener("click", (e) => {
      const ed = e.target.closest("[data-plan-edit]"), cp = e.target.closest("[data-plan-copy]");
      const un = e.target.closest("[data-plan-undo]");
      if (un) undo(P.list.find((t) => t.id === un.dataset.planUndo));
      else if (ed) openEditor(P.list.find((t) => t.id === ed.dataset.planEdit));
      else if (cp) openEditor(P.list.find((t) => t.id === cp.dataset.planCopy), {copy: true});
    });
    $("#workouts").addEventListener("click", (e) => {
      const b = e.target.closest("[data-plan-from]");
      if (b) fromWorkout(b.dataset.planFrom);
    });
    window.addEventListener("beforeunload", (e) => {
      if (P.dirty && $("#plan-dialog").open) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
    reload();
  }

  window.plans = {
    reload,
    setsText: (sets) => setsText(sets),
    // a workout that isn't saved yet (e.g. "I feel lucky") -> the editor, as a new workout
    newFrom: (t) => openEditor({name: t.name, note: t.note, blocks: t.blocks}, {fromName: t.name}),
  };
  init();
})();
