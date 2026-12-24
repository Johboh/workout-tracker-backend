// The exercise library: browse, filter, and open an exercise (its dialog has Edit).
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = (s) => String(s ?? "").replace(
      /[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"}[c]));
  const fold = (s) => String(s ?? "").toLowerCase().normalize("NFD").replace(/[̀-ͯ'’]/g, "");
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const PAGE = 30;
  const X = {all: null, shown: PAGE, loading: null};

  async function load() {
    if (!X.loading) {
      X.loading = fetch("/exercises")
                      .then((r) => {
                        if (!r.ok) throw new Error(`HTTP ${r.status}`);
                        return r.json();
                      })
                      .then((j) => {
                        X.all = j.exercises;
                        for (const e of X.all) {
                          e._q = fold(`${e.name} ${e.aliases.join(" ")} ${e.equipment || ""} ${
                              e.primary_muscles.join(" ")} ${e.secondary_muscles.join(" ")} ${e.note || ""}`);
                        }
                        fillFilters();
                      })
                      .catch((err) => {
                        X.loading = null;
                        throw err;
                      });
    }
    return X.loading;
  }

  function fillFilters() {
    const eq = $("#exl-equipment"), mu = $("#exl-muscle");
    if (eq.options.length > 1) return;
    const count = (f) => X.all.reduce((m, e) => {
      for (const v of f(e)) m.set(v, (m.get(v) || 0) + 1);
      return m;
    }, new Map());
    const eqs = count((e) => [e.equipment || "none"]);
    for (const [v, n] of [...eqs].sort((a, b) => b[1] - a[1])) eq.add(new Option(`${cap(v)} (${n})`, v));
    const ms = count((e) => e.primary_muscles);
    for (const [v] of [...ms].sort((a, b) => a[0].localeCompare(b[0]))) mu.add(new Option(v, v));
  }

  function filtered() {
    const words = fold($("#exl-q").value).split(/\s+/).filter(Boolean);
    const type = $("#exl-type").value, eq = $("#exl-equipment").value, mu = $("#exl-muscle").value;
    const mine = $("#exl-mine").checked, edited = $("#exl-edited").checked;
    const list = X.all.filter(
        (e) => words.every((w) => e._q.includes(w)) && (!type || e.type === type) &&
            (!eq || (e.equipment || "none") === eq) &&
            (!mu || e.primary_muscles.includes(mu) || e.secondary_muscles.includes(mu)) &&
            (!mine || e.logged_workouts) && (!edited || e.edited || e.note || e.custom));
    if ($("#exl-sort").value === "done")
      list.sort((a, b) => b.logged_workouts - a.logged_workouts || a.name.localeCompare(b.name));
    return list;
  }

  function row(e) {
    const tags = [
      e.logged_workouts ?
          `<span class="exl-tag done" title="Workouts you have done it in">${e.logged_workouts}×</span>` :
          "",
      e.per_side ? `<span class="exl-tag" title="One side at a time: ${
                       (e.fields || []).includes("reps") ? "reps" : "time"} per side">per side</span>` :
                   "",
      e.per_hand ? `<span class="exl-tag" title="One in each hand: weight per hand">per hand</span>` : "",
      e.bar_kg != null ? `<span class="exl-tag" title="Loaded with plates on both sides, usually a ${
                             e.bar_kg} kg bar">bar ~${e.bar_kg} kg</span>` :
                         "",
      e.custom ? `<span class="exl-tag edited" title="Created by you${
                     e.variant_of ? `, a variant of ${esc(e.variant_of)}` : ""}">yours</span>` :
                 "",
      e.edited ? `<span class="exl-tag edited" title="Edited: ${esc(Object.keys(e.edited).join(", "))}">edited</span>` :
                 "",
      e.note ? `<span class="exl-tag edited" title="${esc(e.note)}">note</span>` : "",
    ].join("");
    const meta =
        [cap(e.type), e.equipment && cap(e.equipment), e.primary_muscles.join(", ")].filter(Boolean).join(" · ");
    return `<li class="exl-row">
      <div class="exl-main">${bodyFig.nameButton(e.name)}
        <div class="muted small">${esc(meta)}</div></div>
      <div class="exl-tags">${tags}</div></li>`;
  }

  // For whoever provides the videos: folders that are no exercise's, files that cannot be shown, and
  // videos reported as wrong. Nothing when all is well.
  async function videoStatus() {
    const box = $("#exl-videos");
    let v;
    try {
      const r = await fetch("/videos");
      if (!r.ok) return;
      v = await r.json();
    } catch {
      return;
    }
    const names = (l) => l.slice(0, 20).map(esc).join(", ") + (l.length > 20 ? ` and ${l.length - 20} more` : "");
    const parts = [
      v.unmatched_folders.length ? `<p>Video folders that match no exercise: ${names(v.unmatched_folders)}</p>` : "",
      v.ignored_files.length ? `<p>Files in the video folder that are not shown: ${names(v.ignored_files)}</p>` : "",
      ...v.reports.map(
          (r) =>
              `<p>Video reported as wrong: ${bodyFig.nameButton(r.exercise)}${r.comment ? ` “${esc(r.comment)}”` : ""}
        <button type="button" class="link-btn" data-report="${r.id}">Done</button></p>`),
    ];
    box.innerHTML = parts.join("");
    box.hidden = !box.innerHTML;
  }

  async function reportDone(id) {
    try {
      await fetch(`/videos/reports/${id}`, {method: "DELETE"});
    } finally {
      videoStatus();
    }
  }

  async function render(reset = false) {
    const box = $("#exl-list");
    try {
      await load();
    } catch (err) {
      box.innerHTML = `<li class="warn">Could not load exercises: ${esc(err.message)}</li>`;
      return;
    }
    if (reset) X.shown = PAGE;
    const list = filtered();
    $("#exl-count").textContent = `${list.length} of ${X.all.length} exercises`;
    box.innerHTML =
        list.length ? list.slice(0, X.shown).map(row).join("") : `<li class="muted">No exercises match.</li>`;
    $("#exl-more").hidden = list.length <= X.shown;
  }

  function init() {
    if (!$("#exl-list")) return;
    let t;
    $("#exl-q").addEventListener("input", () => {
      clearTimeout(t);
      t = setTimeout(() => render(true), 150);
    });
    for (const id of ["#exl-type", "#exl-equipment", "#exl-muscle", "#exl-mine", "#exl-edited", "#exl-sort"]) {
      $(id).addEventListener("change", () => render(true));
    }
    $("#exl-more").addEventListener("click", () => {
      X.shown += PAGE * 2;
      render();
    });
    $("#exl-videos").addEventListener("click", (e) => {
      const b = e.target.closest("[data-report]");
      if (b) reportDone(b.dataset.report);
    });
    document.addEventListener("video-reported", videoStatus);
    document.addEventListener("exercise-edited", () => {
      if (X.all) {
        X.loading = null;
        render();
      }
    });
    // Load when the section comes near the screen.
    const sec = $("#exercises-section");
    if ("IntersectionObserver" in window) {
      const io = new IntersectionObserver((es) => {
        if (es.some((x) => x.isIntersecting)) {
          io.disconnect();
          render(true);
          videoStatus();
        }
      }, {rootMargin: "400px"});
      io.observe(sec);
    } else {
      render(true);
      videoStatus();
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
