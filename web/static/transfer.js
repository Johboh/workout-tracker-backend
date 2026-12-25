"use strict";
/* Import and export of workouts as a CSV file (server: transfer.py). An import is shown before it is
   done: what is new, what is here already, and a decision for each exercise the library does not
   have. The logbook of a Concept2 monitor is shown by concept2.js. Uses app.js helpers: $, esc, state,
   isoDay, showMessage, loadData. */

(() => {
  const n = (count, word) => `${count.toLocaleString("en-GB")} ${word}${count === 1 ? "" : "s"}`;
  const day = new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "numeric"});
  const when = new Intl.DateTimeFormat("en-GB", {dateStyle: "medium", timeStyle: "short"});
  // log: the plan is one for a Concept2 logbook
  const T = {file: null, name: null, plan: null, log: false, names: null, busy: false, chosen: {}};

  async function send(url, body) {
    const res = await fetch(
        url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body || {})});
    const j = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(j.error || `The server answered HTTP ${res.status}.`), {kind: j.kind});
    return j;
  }

  // ---------- export ----------

  function exportUrl() {
    const all = $("#export-all").checked, q = new URLSearchParams();
    if (!all && $("#export-from").value) q.set("start_date", $("#export-from").value);
    if (!all && $("#export-to").value) q.set("end_date", $("#export-to").value);
    if ($("#export-plain").checked) q.set("own", "false");
    const s = q.toString();
    return `/export.csv${s ? `?${s}` : ""}`;
  }

  function renderExport() {
    const all = $("#export-all").checked, from = $("#export-from").value, to = $("#export-to").value;
    $("#export-dates").hidden = all;
    const chosen = state.workouts.filter((w) => {
      const d = isoDay(new Date(w.start));
      return all || ((!from || d >= from) && (!to || d <= to));
    });
    $("#export-count").textContent =
        from && to && from > to && !all ? "The first day is after the last." : `${n(chosen.length, "workout")}.`;
    const link = $("#export-save");
    link.classList.toggle("off", !chosen.length);
    if (chosen.length) link.href = exportUrl();
    else link.removeAttribute("href");
  }

  function openExport() {
    if (!$("#export-to").value) $("#export-to").value = isoDay(new Date());
    renderExport();
    $("#export-dialog").showModal();
  }

  // ---------- import: the file ----------

  function setError(text) { $("#import-error").textContent = text || ""; }

  function setBusy(on, text) {
    T.busy = on;
    $("#import-do").disabled = on;
    $("#import-file").disabled = on;
    if (on) $("#import-body").setAttribute("aria-busy", "true");
    else $("#import-body").removeAttribute("aria-busy");
    $("#import-busy").textContent = on ? text : "";
  }

  function openImport() {
    T.file = T.plan = null;
    T.log = false;
    $("#import-file").value = "";
    $("#import-plan").innerHTML = "";
    $("#import-do").hidden = true;
    setError("");
    setBusy(false);
    $("#import-dialog").showModal();
    loadPast();
  }

  function base64(file) {
    return new Promise((ok, no) => {
      const r = new FileReader();
      r.onload = () => ok(String(r.result).split(",")[1] || "");
      r.onerror = () => no(new Error("The browser could not read the file."));
      r.readAsDataURL(file);
    });
  }

  async function choose(file) {
    if (!file) return;
    T.plan = null;
    T.chosen = {};
    $("#import-plan").innerHTML = "";
    $("#import-do").hidden = true;
    setError("");
    setBusy(true, "Reading the file…");
    try {
      T.file = await base64(file);
      T.name = file.name;
      const body = {file: T.file, filename: T.name};
      T.log = false;
      T.plan = await send("/import/preview", body).catch((e) => {
        if (e.kind !== "concept2") throw e;
        T.log = true;
        return send("/import/concept2/preview", body);
      });
      if (T.log) {
        concept2Import.render($("#import-plan"), T.plan, T.name);
        return;
      }
      if (T.plan.unknown.length && !T.names) {
        T.names = (await (await fetch("/exercises")).json()).exercises.map((e) => e.name);
        $("#import-names").innerHTML = T.names.map((x) => `<option value="${esc(x)}"></option>`).join("");
      }
      renderPlan();
    } catch (e) {
      T.plan = null;
      setError(e.message);
    } finally {
      setBusy(false);
      if (T.plan) updateButton();
    }
  }

  // ---------- import: what it would do ----------

  function list(items, total, line) {
    return `<ul class="import-list">${items.map((x) => `<li>${line(x)}</li>`).join("")}${
        total > items.length ? `<li class="muted">and ${total - items.length} more</li>` : ""}</ul>`;
  }
  const workout = (w) =>
      `${esc(when.format(new Date(w.start)))} · ${esc(w.name)} <span class="muted">· ${n(w.sets, "set")}</span>`;
  const fold = (title, inner) => `<details class="import-more"><summary>${title}</summary>${inner}</details>`;

  function exerciseRow(u, i) {
    const d = u.default, was = T.chosen[u.name];  // chosen before the list was drawn again
    const now = was?.value ?? (d.to ? `to:${d.to}` : d.create ? "create" : "skip");
    const opt = (v, text) => `<option value="${esc(v)}"${v === now ? " selected" : ""}>${esc(text)}</option>`;
    const opts = u.suggestions.map((s) => opt(`to:${s}`, s)).join("");
    return `<div class="import-ex" data-i="${i}">
      <div><strong>${esc(u.name)}</strong><div class="muted small">${n(u.sets, "set")} in ${
        n(u.workouts, "workout")}</div></div>
      <div class="import-as">
        <select aria-label="What to do with ${esc(u.name)}">
          ${opts ? `<optgroup label="Similar exercises">${opts}</optgroup>` : ""}
          ${opt("other", "Another exercise…")}
          ${u.can_create ? opt("create", "Create it as my own exercise") : ""}
          ${opt("skip", "Leave its sets out")}
        </select>
        <input list="import-names" placeholder="Type a name" autocomplete="off" aria-label="Exercise for ${
        esc(u.name)}" value="${esc(was?.other ?? "")}"${now === "other" ? "" : " hidden"}>
      </div></div>`;
  }

  function renderPlan() {
    const p = T.plan, c = p.counts;
    const out = [];
    if (!p.workouts) out.push(`<p>There are no workouts in this file.</p>`);
    else
      out.push(`<p><strong>${esc(T.name)}</strong>: ${n(p.workouts, "workout")}, ${n(p.sets, "set")}${
          p.from ? `, ${esc(day.format(new Date(p.from)))} – ${esc(day.format(new Date(p.to)))}` : ""}</p>`);
    const facts = [];
    if (p.workouts)
      facts.push(
          c.new ? fold(`<strong>${n(c.new, "new workout")}</strong>`, list(p.new, c.new, workout)) :
                  `<p><strong>No new workouts</strong></p>`);
    if (c.same) facts.push(`<p>${n(c.same, "workout")} already here. Nothing to do.</p>`);
    if (c.different)
      facts.push(fold(
          `${n(c.different, "workout")} already here with other values. Yours stay as they are.`,
          list(p.different, c.different, workout)));
    if (c.unreadable || c.unreadable_lines)
      facts.push(fold(
          `<span class="warn">${n(c.unreadable, "workout")} left out: ${
              n(c.unreadable_lines, "line")} in the file cannot be read.</span>`,
          list(p.unreadable, c.unreadable_lines, (x) => `Line ${x.line}: ${esc(x.message)}`)));
    if (c.overlap)
      facts.push(
          fold(
              `${n(c.overlap, "workout")} at the same time as one you have, so maybe the same`,
              list(
                  p.overlap, c.overlap,
                  (w) => `${workout(w)}<br><span class="muted">you have: ${
                      esc(when.format(new Date(w.other.start)))} · ${esc(w.other.name)}</span>`)) +
          `<label class="check"><input id="import-overlap" type="checkbox"><span>Import ${
              c.overlap === 1 ? "it" : "them"} anyway</span></label>`);
    if (p.matched.length)
      facts.push(fold(
          `${n(p.matched.length, "exercise name")} spelled differently, matched to the library`,
          list(p.matched, p.matched.length, (m) => `${esc(m.name)} → ${esc(m.to)}`)));
    for (const x of p.notes) facts.push(`<p class="muted">${esc(x)}</p>`);
    out.push(`<div class="import-facts">${facts.join("")}</div>`);
    out.push(`<div id="import-unknown"></div>`);
    $("#import-plan").innerHTML = out.join("");
    renderUnknown();
  }

  const overlapping = () => !!$("#import-overlap")?.checked;
  const needed = () => T.plan.unknown.filter((u) => overlapping() || !u.only_in_overlapping);

  function renderUnknown() {
    const list = needed();
    $("#import-unknown").innerHTML = list.length ? `<h3>${n(list.length, "exercise")} the library does not have</h3>
      <p class="muted small">Choose what each one is here. Your own exercises get their muscles and equipment when you edit them in the library.</p>
      ${list.map(exerciseRow).join("")}` :
                                                   "";
  }

  // {name: decision}, or null while one is not chosen.
  function decisions() {
    const out = {}, list = needed();
    for (const row of document.querySelectorAll("#import-unknown .import-ex")) {
      const v = row.querySelector("select").value, u = list[+row.dataset.i];
      if (v === "other") {
        const name = row.querySelector("input").value.trim();
        if (!T.names.includes(name)) return null;
        out[u.name] = {to: name};
      } else out[u.name] = v === "create" ? {create: true} : v === "skip" ? {skip: true} : {to: v.slice(3)};
    }
    return out;
  }

  function updateButton() {
    if (T.log) {
      const {label, problem} = concept2Import.result(), b = $("#import-do");
      b.hidden = !label;
      b.textContent = label;
      b.disabled = T.busy || !!problem;
      setError(problem);
      return;
    }
    const count = T.plan.counts.new + (overlapping() ? T.plan.counts.overlap : 0), b = $("#import-do");
    b.hidden = !count;
    b.textContent = `Import ${n(count, "workout")}`;
    b.disabled = T.busy || !decisions();
  }

  // Sends the file with what was chosen, and says what was done.
  async function runLog() {
    const {entries} = concept2Import.result();
    const r = await send("/import/concept2", {file: T.file, filename: T.name, entries});
    const done = [r.updates && `updated ${n(r.updates, "set")}`, r.workouts && `added ${n(r.workouts, "workout")}`];
    const text = done.filter(Boolean).join(" and ");
    return text ? `${text[0].toUpperCase()}${text.slice(1)}. You can undo it under Import.` :
                  "Left out. You find them under Import if you change your mind.";
  }
  async function runFile() {
    const r =
        await send("/import", {file: T.file, filename: T.name, exercises: decisions(), overlapping: overlapping()});
    return `Imported ${n(r.workouts, "workout")} with ${n(r.sets, "set")}. You can undo it under Import.`;
  }

  async function run() {
    if (T.busy || !T.plan || $("#import-do").hidden || (T.log ? concept2Import.result().problem : !decisions())) return;
    setError("");
    setBusy(true, "Importing…");
    let failed = "";
    try {
      const message = await (T.log ? runLog() : runFile());
      await changed();
      $("#import-dialog").close();
      showMessage(message, true);
    } catch (e) {
      failed = e.message;
    } finally {
      setBusy(false);
      if (T.plan) updateButton();
      if (failed) setError(failed);
    }
  }

  // The history changed: load it again, and the exercise lists (how often each is done, new ones).
  async function changed() {
    T.names = null;
    await loadData();
    document.dispatchEvent(new CustomEvent("exercise-edited", {detail: null}));
  }

  // ---------- earlier imports ----------

  let past = new Map();
  const pastText = (i) => [i.workouts || !i.updates ? n(i.workouts, "workout") : "",
                           i.updates ? `${n(i.updates, "set")} updated` : ""]
                              .filter(Boolean)
                              .join(", ");

  async function loadPast() {
    const box = $("#import-past");
    try {
      const {imports} = await (await fetch("/imports")).json();
      past = new Map(imports.map((i) => [i.id, i]));
      box.innerHTML = imports.length ?
          `<h3>Earlier imports</h3>${
              imports
                  .map(
                      (i) => `<div class="import-row">
        <div>${esc(when.format(new Date(i.created_at)))} · ${pastText(i)}<div class="muted small">${
                          esc(i.filename || "")}</div></div>
        ${
                          i.undone_at ? `<span class="muted small">Undone</span>` :
                              i.left || i.updates_left ?
                                        `<button type="button" class="btn sm" data-undo="${i.id}">Undo</button>` :
                                        ""}
      </div>`).join("")}` :
          "";
    } catch (e) {
      box.innerHTML = `<p class="warn small">Could not load the earlier imports.</p>`;
    }
  }

  async function undo(b) {
    const i = past.get(+b.dataset.undo), kept = i.workouts - i.left, keptSets = (i.updates || 0) - i.updates_left;
    const ask = [
      i.left && `Delete the ${n(i.left, "workout")} of this import?`,
      i.updates_left && `Give ${n(i.updates_left, "set")} the old values back?`,
      kept && `${n(kept, "workout")} you have edited or deleted since ${kept === 1 ? "is" : "are"} left alone.`,
      keptSets && `${n(keptSets, "set")} with other values by now ${keptSets === 1 ? "is" : "are"} left alone.`,
      "You can import the file again.",
    ];
    if (!confirm(ask.filter(Boolean).join(" "))) return;
    b.disabled = true;
    setError("");
    try {
      const r = await send(`/imports/${b.dataset.undo}/undo`);
      await changed();
      $("#import-dialog").close();
      const done = [
        r.workouts || !r.updates ? `${n(r.workouts, "workout")} deleted` : "",
        r.updates ? `${n(r.updates, "set")} as before` : ""
      ];
      showMessage(`Undone: ${done.filter(Boolean).join(", ")}.`, true);
    } catch (e) {
      setError(e.message);
      b.disabled = false;
    }
  }

  // ---------- events ----------

  $("#export-btn").addEventListener("click", openExport);
  $("#export-form").addEventListener("input", renderExport);
  $("#export-save").addEventListener("click", (e) => {
    if (!e.currentTarget.href) e.preventDefault();
    else $("#export-dialog").close();
  });
  $("#import-btn").addEventListener("click", openImport);
  $("#import-file").addEventListener("change", (e) => choose(e.target.files[0]));
  $("#import-form").addEventListener("submit", (e) => {
    e.preventDefault();
    run();
  });
  $("#import-plan").addEventListener("input", (e) => {
    if (T.log) {
      concept2Import.changed(e.target);
      updateButton();
      return;
    }
    if (e.target.id === "import-overlap") renderUnknown();
    if (e.target.matches(".import-as select")) {
      const other = e.target.nextElementSibling;
      other.hidden = e.target.value !== "other";
      if (!other.hidden) other.focus();
    }
    const row = e.target.closest(".import-ex");
    if (row)
      T.chosen[needed()[+row.dataset.i].name] = {
        value: row.querySelector("select").value,
        other: row.querySelector("input").value
      };
    updateButton();
  });
  $("#import-past").addEventListener("click", (e) => {
    const b = e.target.closest("[data-undo]");
    if (b) undo(b);
  });
  for (const b of document.querySelectorAll("[data-close]"))
    b.addEventListener("click", () => {
      if (!T.busy) b.closest("dialog").close();
    });
  $("#import-dialog").addEventListener("cancel", (e) => {
    if (T.busy) e.preventDefault();
  });
})();
