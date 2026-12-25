"use strict";
/* The part of the import dialog for a Concept2 monitor's logbook (server: concept2.py): each entry of the
   log with what to do with it. transfer.js has the dialog, sends the file and does the rest. Uses app.js
   helpers: esc, clock, timeToSec. */

const concept2Import = (() => {
  const n = (count, word, many = `${word}s`) => `${count.toLocaleString("en-GB")} ${count === 1 ? word : many}`;
  const entries = (count) => n(count, "entry", "entries");
  const day = new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "numeric"});
  const when = new Intl.DateTimeFormat("en-GB", {dateStyle: "medium", timeStyle: "short"});
  const hour = new Intl.DateTimeFormat("en-GB", {timeStyle: "short"});
  const FIELDS = {
    distanceKM: ["distance", (v) => metres(v * 1000)],
    time: ["time", (v) => clock(timeToSec(v))],
    calories: ["calories", String],
    "time-per-500": ["pace", (v) => pace(v)],
    rpm: ["strokes per minute", String],
    heartRate: ["heart rate", String],
  };
  let plan = null, rows = new Map(), choices = new Map(), starts = new Map();

  // To the metre: 1995 m is another piece than 2000 m.
  const metres = (m) => `${Math.round(m).toLocaleString("en-GB")} m`;
  function pace(sec) {
    const s = Math.round(sec * 10) / 10, m = Math.floor(s / 60);
    return `${m}:${(s - m * 60).toFixed(1).padStart(4, "0")}`;
  }
  // The value of a datetime-local input, and back.
  function local(ms) {
    const d = new Date(ms), p = (x) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  // ---------- an entry ----------

  // A choice is "" (none yet), "skip", "set:<id>" or "new:<exercise>".
  const first = (r) => r.status === "update" ? `set:${r.set}` : r.status === "earlier" ? "skip" : "";
  const chosen = (r) => choices.get(r.key) ?? first(r);

  function changesText(r, s) {
    const out = Object.entries(s.changes).filter(([k]) => FIELDS[k]).map(([k, [before, after]]) => {
      const [name, show] = FIELDS[k];
      const text = `${name} ${!before ? "" : `${esc(show(before))} → `}${esc(show(after))}`;
      // Another distance: maybe not the same after all.
      return k === "distanceKM" && before ? `<span class="warn">${text}</span>` : text;
    });
    return out.length ? out.join(" · ") : "Nothing changes.";
  }

  function details(r) {
    const c = chosen(r);
    if (c.startsWith("set:")) {
      const s = r.sets.find((x) => x.id === c.slice(4));
      return `<div class="small">In <strong>${esc(s.workout)}</strong>, ${esc(when.format(new Date(s.start)))}: ${
          changesText(r, s)}</div>`;
    }
    if (c.startsWith("new:"))
      return `<label class="c2-start small">Started <input type="datetime-local" required value="${
          local(starts.get(r.key) ?? r.start)}"></label>`;
    if (c === "" && r.workouts.length)
      return `<div class="muted small">You have that day: ${
          r.workouts.map((w) => `${esc(w.name)} at ${esc(hour.format(new Date(w.start)))}`).join(", ")}</div>`;
    return "";
  }

  function options(r) {
    const c = chosen(r);
    const opt = (v, text) => `<option value="${esc(v)}"${v === c ? " selected" : ""}>${esc(text)}</option>`;
    const set = (s) => opt(`set:${s.id}`, [
      s.exercise, s.metres && metres(s.metres), s.time && clock(timeToSec(s.time)), s.workout
    ].filter(Boolean).join(" · "));
    return `${r.status === "ask" ? opt("", "What was this?") : ""}
      ${r.sets.length ? `<optgroup label="Update a set">${r.sets.map(set).join("")}</optgroup>` : ""}
      <optgroup label="Add a new workout">${plan.machines.map((m) => opt(`new:${m}`, m)).join("")}</optgroup>
      ${opt("skip", "Don’t import")}`;
  }

  function row(r) {
    const facts = [
      r.pace && `${pace(r.pace)} /500 m`, r.rpm && `${r.rpm} strokes per minute`,
      r.heart_rate && `heart rate ${r.heart_rate}`
    ].filter(Boolean);
    const title = `${when.format(new Date(r.ended))}, ${metres(r.metres)}`;
    return `<div class="import-ex" data-key="${esc(r.key)}">
      <div><strong>${metres(r.metres)} in ${clock(Math.round(r.sec))}</strong> <span class="muted">· ${
        esc(when.format(new Date(r.ended)))}</span>
        <div class="muted small">${facts.join(" · ")}${
        r.status === "earlier" ?
            ` · ${r.before === "imported" ? "imported before, deleted since" : "left out before"}` :
            ""}</div>
        <div class="c2-details">${details(r)}</div></div>
      <div class="import-as"><select aria-label="What to do with ${esc(title)}">${options(r)}</select></div></div>`;
  }

  // ---------- all of them ----------

  const of = (status) => plan.rows.filter((r) => r.status === status);

  function group(status) {
    const list = of(status);
    if (!list.length) return "";
    if (status === "update")
      return `<h3>${n(list.length, "set")} in your workouts to update</h3>${list.map(row).join("")}`;
    if (status === "earlier")
      return `<details class="import-more"><summary>${entries(list.length)} you left out or deleted before</summary>${
          list.map(row).join("")}</details>`;
    const all = list.length > 1 ? `<label class="c2-all">All of these are
        <select id="c2-all"><option value="">…</option>${
                                      plan.machines.map((m) => `<option value="new:${esc(m)}">${esc(m)}</option>`)
                                          .join("")}<option value="skip">not to be imported</option></select></label>` :
                                  "";
    return `<h3>${entries(list.length)} that ${list.length === 1 ? "needs" : "need"} your choice</h3>
      <p class="muted small">The logbook does not say which machine was used, and no set of that day is clearly the same. The time in the logbook is when you finished. A new workout starts that much earlier, and you can change it. Entries without a choice will be here next time.</p>
      ${all}${list.map(row).join("")}`;
  }

  function render(box, p, name) {
    plan = p;
    rows = new Map(p.rows.map((r) => [r.key, r]));
    choices = new Map();
    starts = new Map();
    const c = p.counts, facts = [];
    if (c.same)
      facts.push(`<p>${entries(c.same)} ${c.same === 1 ? "is" : "are"} in your workouts already. Nothing to do.</p>`);
    if (c.unreadable)
      facts.push(`<details class="import-more"><summary><span class="warn">${
          n(c.unreadable, "line")} cannot be read and will be left out.</span></summary><ul class="import-list">${
          p.unreadable.map((x) => `<li>Line ${x.line}: ${esc(x.message)}</li>`).join("")}</ul></details>`);
    box.innerHTML = `<p><strong>${esc(name)}</strong>: the logbook of a Concept2 monitor, ${entries(p.entries)}${
        p.from ? `, ${esc(day.format(new Date(p.from)))} – ${esc(day.format(new Date(p.to)))}` : ""}</p>
      <div class="import-facts">${facts.join("")}</div>
      <div id="c2-rows">${["update", "ask", "earlier"].map(group).join("")}</div>`;
  }

  function redraw(el) {
    const r = rows.get(el.dataset.key);
    el.querySelector(".c2-details").innerHTML = details(r);
    el.querySelector("select").value = chosen(r);
  }

  // An input or select in the plan has another value.
  function changed(target) {
    if (target.id === "c2-all") {
      if (!target.value) return;
      for (const r of of ("ask")) choices.set(r.key, target.value);
      for (const el of document.querySelectorAll("#c2-rows .import-ex")) redraw(el);
      target.value = "";
      return;
    }
    const el = target.closest("#c2-rows .import-ex");
    if (!el) return;
    if (target.matches("select")) {
      choices.set(el.dataset.key, target.value);
      redraw(el);
    } else if (target.value) {
      // The input has no seconds: the log's own start stays as it is.
      const r = rows.get(el.dataset.key);
      starts.set(r.key, target.value === local(r.start) ? r.start : new Date(target.value).getTime());
    } else starts.set(el.dataset.key, null);
  }

  // {entries, label, problem}: what to send, the button's text, and what is in the way.
  function result() {
    const send = {}, used = new Set(), count = {set: 0, new: 0, skip: 0};
    let problem = "";
    for (const r of plan.rows) {
      const c = chosen(r);
      if (!c || (c === "skip" && r.status === "earlier")) continue;
      if (c === "skip") {
        send[r.key] = {skip: true};
        count.skip++;
      } else if (c.startsWith("set:")) {
        const id = c.slice(4);
        if (used.has(id)) problem = "Two entries update the same set. Choose something else for one of them.";
        used.add(id);
        send[r.key] = {set: id};
        count.set++;
      } else {
        const start = starts.has(r.key) ? starts.get(r.key) : r.start;
        if (start == null) problem = "A new workout has no date and time.";
        else if (start > Date.now()) problem = "A new workout starts in the future.";
        send[r.key] = {new: c.slice(4), start};
        count.new ++;
      }
    }
    const parts =
        [count.set && `update ${n(count.set, "set")}`, count.new && `add ${n(count.new, "workout")}`].filter(Boolean);
    const text = parts.join(" and ") || (count.skip ? `leave out ${entries(count.skip)}` : "");
    return {entries: send, problem, label: text && text[0].toUpperCase() + text.slice(1)};
  }

  return {render, changed, result};
})();
