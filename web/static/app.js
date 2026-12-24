"use strict";
/* Workout Tracker page: loads every set once (/data?all=true) and does all
   filtering and aggregation here, so changing the range is instant. */

const $ = (s) => document.querySelector(s);
const DAY = 86400000;
const LIST_PAGE = 20;
const RANGE_DAYS = ["7", "14", "30", "90", "365"];

const state = {
  workouts: [],         // all workouts, oldest first
  volumeFactors: {},    // exercise -> 2 or 4: volume counts both hands / both sides (from /data)
  sessions: new Map(),  // exercise -> [{start, workout, metrics...}] oldest first
  records: [],          // personal records (all time)
  prEvents: new Map(),  // workout start -> [{exercise, label, display}]
  colorOf: new Map(),   // workout name -> css var (fixed per name, by frequency)
  range: null,
  listShown: LIST_PAGE,
  charts: {},
};

// ---------- formatting ----------

const fmtDay = new Intl.DateTimeFormat("en-GB", {weekday: "short", day: "numeric", month: "short", year: "numeric"});
const fmtShort = new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short"});
const fmtShortY = new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", year: "2-digit"});
const fmtMonth = new Intl.DateTimeFormat("en-GB", {month: "short"});
const fmtMonthY = new Intl.DateTimeFormat("en-GB", {month: "short", year: "numeric"});
const fmtTime = new Intl.DateTimeFormat("en-GB", {hour: "2-digit", minute: "2-digit"});
const fmtFull = new Intl.DateTimeFormat("en-GB", {dateStyle: "medium", timeStyle: "short"});
const nf = new Intl.NumberFormat("en-GB", {maximumFractionDigits: 1});

function esc(s) {
  return String(s ?? "").replace(
      /[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"}[c]));
}
function kg(v) { return `${nf.format(v)} kg`; }
function dist(km) { return km < 1 ? `${nf.format(km * 1000)} m` : `${nf.format(km)} km`; }
function volumeText(v) { return v >= 10000 ? `${nf.format(v / 1000)} t` : `${nf.format(Math.round(v))} kg`; }
function clock(sec) {
  sec = Math.round(sec);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
function duration(min) {
  min = Math.round(min);
  if (min >= 600) return `${Math.round(min / 60)} h`;
  return min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min} min`;
}
function ago(date) {
  const s = (Date.now() - date.getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  const d = Math.floor(s / 86400);
  return d === 1 ? "yesterday" : `${d} days ago`;
}
function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

// ---------- dates (local time) ----------

function midnight(d) {
  const x = new Date(d);
  x.setHours(0, 0, 0, 0);
  return x;
}
function addDays(d, n) {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
}
function isoDay(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function parseDay(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || "");
  return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
}
function mondayOf(d) {
  const x = midnight(d);
  return addDays(x, -((x.getDay() + 6) % 7));
}

// ---------- data model ----------

function timeToSec(t) {
  if (t == null || t === "") return null;
  return String(t).split(":").map(Number).reduce((a, b) => a * 60 + b, 0);
}

// How the equipment is set up for an exercise in a workout (the API's setup keys, see /doc).
const SETUPS = [
  {
    k: "incline",
    label: "Bench notch",
    min: 0,
    max: 30,
    help: "The bench's notch, counted from the bottom",
    check: "Done on a bench with adjustable incline",
    checkHelp: "each workout records the notch used, counted from the bottom"
  },
  {
    k: "damper",
    label: "Damper",
    min: 1,
    max: 10,
    help: "The rowing machine's damper setting, 1 to 10",
    check: "A rowing machine with a damper",
    checkHelp: "each workout records the damper setting used, 1 to 10"
  },
];

// "bench notch 3" for {incline: 3}, "damper 7" for {damper: 7}.
function setupText(setup) {
  return Object.entries(setup || {})
      .map(([k, v]) => `${(SETUPS.find((d) => d.k === k)?.label || k).toLowerCase()} ${v}`)
      .join(", ");
}

// An exercise's setup as the editors' strings, {incline: "3", damper: ""}.
function setupToEdit(setup) {
  return Object.fromEntries(SETUPS.map((d) => [d.k, setup?.[d.k] != null ? String(setup[d.k]) : ""]));
}

function toSet(e) {
  const s = {
    weight: e.weight,
    reps: e.reps,
    extra: e.extraWeight || 0,
    sec: timeToSec(e.time),
    km: e.distanceKM,
    m: e.distanceM,
    warmup: !!e.warmup,
    fail: !!e.fail,
    comment: e.setComment,
    special: e.specialset || "",  // "round": part of a circuit, "emom": every minute on the minute
    checked: e.checked,           // when the set was ticked off (epoch ms)
    hr: e.heartRate,              // the average, beats per minute
  };
  if (s.km != null) s.kind = "cardio";
  else if (s.m != null && s.reps == null && (s.weight != null || s.extra)) {  // loaded carry: kg × metres
    s.kind = "carry";
    if (s.weight == null) s.weight = s.extra;
  } else if (s.m != null && s.reps == null) {
    s.kind = "cardio";
    s.km = s.m / 1000;
  } else if (s.sec != null && s.reps == null) s.kind = "timed";
  else if (s.weight == null && (e.bodyweight != null || s.reps != null)) s.kind = "bodyweight";
  else s.kind = "weighted";
  // Volume = what was really moved: weights are logged per hand and reps per side, so the
  // server's volume_factors double them for both hands / both sides (records use the logged values).
  s.volume = (s.warmup                    ? 0 :
                  s.kind === "weighted"   ? (s.weight || 0) * (s.reps || 0) :
                  s.kind === "bodyweight" ? s.extra * (s.reps || 0) :
                                            0) *
      (state.volumeFactors[e.exercise] || 1);
  return s;
}

function buildWorkouts(entries) {
  const byStart = new Map();
  for (const e of entries) {
    let w = byStart.get(e.start);
    if (!w) {
      w = {
        start: e.start,
        end: e.end,
        name: e.workout || "Workout",
        comment: e.workoutComment,
        exercises: [],
        _ex: new Map(),
        order: [],
        swapped: {},
        setup: {}
      };
      byStart.set(e.start, w);
    }
    if (e.swappedFrom) w.swapped[e.exercise] = {from: e.swappedFrom, kept: !!e.swapKept};
    if (e.setup) w.setup[e.exercise] = e.setup;
    let x = w._ex.get(e.exercise);
    if (!x) {
      x = {name: e.exercise, sets: []};
      w._ex.set(e.exercise, x);
      w.exercises.push(x);
    }
    const set = toSet(e);
    x.sets.push(set);
    w.order.push({name: e.exercise, set});
  }
  const workouts = [...byStart.values()].sort((a, b) => a.start - b.start);
  for (const w of workouts) {
    delete w._ex;
    w.date = new Date(w.start);
    w.minutes = w.end && w.end > w.start ? (w.end - w.start) / 60000 : 0;
    w.sets = 0;
    w.volume = 0;
    for (const x of w.exercises) {
      const counts = {};
      for (const s of x.sets) counts[s.kind] = (counts[s.kind] || 0) + 1;
      x.kind = Object.entries(counts).sort((a, b) => b[1] - a[1])[0][0];
      for (const s of x.sets)
        if (!s.warmup) {
          w.sets++;
          w.volume += s.volume;
        }
    }
    w.blocks = buildBlocks(w.order);
    delete w.order;
  }
  return workouts;
}

function majorityKind(sets) {
  const counts = {};
  for (const s of sets) counts[s.kind] = (counts[s.kind] || 0) + 1;
  return Object.entries(counts).sort((a, b) => b[1] - a[1])[0][0];
}

// For display, in the order done: ordinary exercises (all their sets together) and
// circuits (consecutive special sets, split into rounds: a round ends when an exercise repeats).
function buildBlocks(order) {
  const blocks = [], byName = new Map();
  let circ = null;
  for (const {name, set} of order) {
    if (set.special) {
      if (!circ || circ.special !== set.special) {
        circ = {type: "circuit", special: set.special, rounds: [[]]};
        blocks.push(circ);
      }
      let round = circ.rounds[circ.rounds.length - 1];
      if (round.some((r) => r.name === name)) {
        round = [];
        circ.rounds.push(round);
      }
      round.push({name, set});
    } else {
      circ = null;
      let b = byName.get(name);
      if (!b) {
        b = {type: "ex", x: {name, sets: []}};
        byName.set(name, b);
        blocks.push(b);
      }
      b.x.sets.push(set);
    }
  }
  for (const b of blocks)
    if (b.type === "ex") b.x.kind = majorityKind(b.x.sets);
  return blocks;
}

// Per exercise and workout: the best values of its working sets.
function sessionMetrics(x) {
  const work = x.sets.filter((s) => !s.warmup && s.kind === x.kind && !s.fail);
  if (!work.length) return null;
  const m = {};
  if (x.kind === "weighted") {
    for (const s of work) {
      if (s.weight == null || !s.reps) continue;
      if (m.topWeight == null || s.weight > m.topWeight || (s.weight === m.topWeight && s.reps > m.topReps)) {
        m.topWeight = s.weight;
        m.topReps = s.reps;
      }
      const e1 = s.reps === 1 ? s.weight : s.reps <= 12 ? s.weight * (1 + s.reps / 30) : null;
      if (e1 != null && (m.e1rm == null || e1 > m.e1rm)) m.e1rm = Math.round(e1 * 10) / 10;
    }
  } else if (x.kind === "bodyweight") {
    for (const s of work) {
      if (s.reps && (m.maxReps == null || s.reps > m.maxReps)) {
        m.maxReps = s.reps;
        m.maxRepsExtra = s.extra;
      }
      if (s.extra > 0 && (m.maxExtra == null || s.extra > m.maxExtra)) m.maxExtra = s.extra;
    }
  } else if (x.kind === "timed") {
    for (const s of work)
      if (s.sec && (m.maxSec == null || s.sec > m.maxSec)) m.maxSec = s.sec;
  } else if (x.kind === "carry") {
    for (const s of work) {
      if (s.weight != null &&
          (m.topWeight == null || s.weight > m.topWeight || (s.weight === m.topWeight && s.m > m.topWeightM))) {
        m.topWeight = s.weight;
        m.topWeightM = s.m;
      }
      if (s.m && (m.maxM == null || s.m > m.maxM || (s.m === m.maxM && s.weight > m.maxMWeight))) {
        m.maxM = s.m;
        m.maxMWeight = s.weight;
      }
    }
  } else {
    for (const s of work) {
      if (s.km && (m.maxKm == null || s.km > m.maxKm)) m.maxKm = s.km;
      if (s.km > 0 && s.sec > 0) {
        const k = `t${Math.round(s.km * 1000)}`;  // best time per distance, e.g. t5000
        if (m[k] == null || s.sec < m[k]) m[k] = s.sec;
        const pace = s.sec / (s.km * 2);
        if (m.pace == null || pace < m.pace) {
          m.pace = pace;
          m.paceKm = s.km;
          m.paceSec = s.sec;
        }
      }
    }
  }
  return Object.keys(m).length ? m : null;
}

// Which metrics count as records, per kind of exercise. Est. 1RM is not one (more reps at the same
// weight is not a record); it is still charted, see CHART_SHOW.
const RECORDS = {
  weighted: [
    {key: "topWeight", label: "Heaviest set", show: (m) => `${kg(m.topWeight)} × ${m.topReps}`},
  ],
  bodyweight: [
    {
      key: "maxReps",
      label: "Most reps",
      show: (m) => `${m.maxReps} reps${m.maxRepsExtra ? ` (+${kg(m.maxRepsExtra)})` : ""}`
    },
    {key: "maxExtra", label: "Most added weight", show: (m) => `+${kg(m.maxExtra)}`},
  ],
  timed: [{key: "maxSec", label: "Longest", show: (m) => clock(m.maxSec)}],
  carry: [
    {key: "topWeight", label: "Heaviest carry", show: (m) => `${kg(m.topWeight)} × ${nf.format(m.topWeightM)} m`},
    {key: "maxM", label: "Longest distance", show: (m) => `${nf.format(m.maxM)} m @ ${kg(m.maxMWeight)}`},
  ],
  cardio: [{key: "maxKm", label: "Longest distance", show: (m) => dist(m.maxKm)}],
};

// Charted metrics that are not records: how to show a value.
const CHART_SHOW = {
  e1rm: (m) => kg(m.e1rm)
};

// Pace is only comparable at the same distance: one "Fastest <distance>" record per distance.
function distanceKeys(list) {
  const count = new Map();
  for (const s of list)
    for (const k of Object.keys(s))
      if (/^t\d+$/.test(k)) count.set(k, (count.get(k) || 0) + 1);
  return count;
}
function distanceDef(key) {
  const metres = +key.slice(1);
  return {
    key,
    label: `Fastest ${dist(metres / 1000)}`,
    lower: true,
    metres,
    show: (m) => `${clock(m[key])} (${clock(m[key] / (metres / 500))} /500 m)`
  };
}
function recordDefs(kind, list) {
  if (kind !== "cardio") return RECORDS[kind];
  const keys = [...distanceKeys(list).keys()].sort((a, b) => a.slice(1) - b.slice(1));
  return [...RECORDS.cardio, ...keys.map(distanceDef)];
};

function buildRecords(workouts) {
  const sessions = new Map(), kinds = new Map();
  for (const w of workouts) {
    for (const x of w.exercises) {
      const m = sessionMetrics(x);
      if (!m) continue;
      if (!sessions.has(x.name)) sessions.set(x.name, []);
      sessions.get(x.name).push({start: w.start, workout: w, ...m});
      kinds.set(x.name, x.kind);
    }
  }
  const records = [], prEvents = new Map(), defsByName = new Map();
  for (const [name, list] of sessions) {
    const defs = recordDefs(kinds.get(name), list);
    defsByName.set(name, defs);
    for (const def of defs) {
      let best = null;
      for (const s of list) {
        const v = s[def.key];
        if (v == null) continue;
        const better = best == null || (def.lower ? v < best[def.key] : v > best[def.key]);
        if (!better) continue;
        if (best != null) {  // the first session sets the baseline, it is not a PR
          if (!prEvents.has(s.start)) prEvents.set(s.start, []);
          prEvents.get(s.start).push({exercise: name, label: def.label, display: def.show(s)});
        }
        best = s;
      }
      if (best)
        records.push(
            {exercise: name, label: def.label, display: def.show(best), start: best.start, value: best[def.key]});
    }
  }
  records.sort((a, b) => a.exercise.localeCompare(b.exercise));
  return {sessions, kinds, records, prEvents, defsByName};
}

// Fixed colour per workout name (most frequent first); everything after slot 4 is "Other".
function assignColors(workouts) {
  const freq = new Map();
  for (const w of workouts) freq.set(w.name, (freq.get(w.name) || 0) + 1);
  const names = [...freq.entries()].sort((a, b) => b[1] - a[1]).map((e) => e[0]);
  const map = new Map();
  names.forEach((n, i) => map.set(n, i < 4 ? `--series-${i + 1}` : "--series-other"));
  return map;
}

// ---------- range ----------

function readRangeFromUrl() {
  const p = new URLSearchParams(location.search);
  const year = new Date().getFullYear();
  if (p.get("all") === "true") return {mode: "all"};
  if (p.get("start_date")) {
    if (p.get("start_date") === `${year}-01-01` && !p.get("end_date")) return {mode: "year"};
    return {mode: "custom", from: p.get("start_date"), to: p.get("end_date") || isoDay(new Date())};
  }
  const days = p.get("days") || "7";
  return RANGE_DAYS.includes(days) ?
      {mode: days} :
      {mode: "custom", from: isoDay(addDays(new Date(), 1 - +days)), to: isoDay(new Date())};
}

function writeRangeToUrl(r) {
  const p = new URLSearchParams();
  if (r.mode === "all") p.set("all", "true");
  else if (r.mode === "year") p.set("start_date", `${new Date().getFullYear()}-01-01`);
  else if (r.mode === "custom") {
    p.set("start_date", r.from);
    p.set("end_date", r.to);
  } else if (r.mode !== "7") p.set("days", r.mode);
  const q = p.toString();
  history.replaceState(null, "", q ? `?${q}` : location.pathname);
}

// -> {from, to (Date, local midnight, inclusive), prev: {from, to} | null, text}
function resolveRange(r) {
  const today = midnight(new Date());
  let from, to = today, compare = true, text;
  if (r.mode === "all") {
    from = state.workouts.length ? midnight(state.workouts[0].date) : today;
    compare = false;
    text = "All time";
  } else if (r.mode === "year") {
    from = new Date(today.getFullYear(), 0, 1);
    compare = false;
    text = `${today.getFullYear()}`;
  } else if (r.mode === "custom") {
    from = parseDay(r.from) || today;
    to = parseDay(r.to) || today;
    if (from > to) [from, to] = [to, from];
  } else {
    from = addDays(today, 1 - +r.mode);
  }
  const days = Math.round((to - from) / DAY) + 1;
  text = text || `${fmtShortY.format(from)} – ${fmtShortY.format(to)}`;
  const prev = compare ? {from: addDays(from, -days), to: addDays(from, -1)} : null;
  return {from, to, days, prev, text: `${text} · ${days} day${days === 1 ? "" : "s"}`};
}

function inRange(t, r) { return t >= r.from.getTime() && t < addDays(r.to, 1).getTime(); }

// ---------- rendering ----------

function render() {
  const r = state.range = resolveRange(state.rangeSel);
  $("#range-text").textContent = r.text;
  if (!state.kinds) return;  // a range chosen before the data has loaded: drawn when it has
  const ws = state.workouts.filter((w) => inRange(w.start, r));
  const prev = r.prev ? state.workouts.filter((w) => inRange(w.start, r.prev)) : null;
  renderTiles(ws, prev, r);
  renderHeatmap(r);
  renderVolume(ws, r);
  renderExerciseOptions(ws);
  renderProgress(r);
  renderRecords(r);
  renderWorkouts(ws);
  loadStats(r);
  bodyFig.period(isoDay(r.from), isoDay(r.to));
}

// ---------- server-side stats (/stats) ----------

let statsSeq = 0;
async function loadStats(r) {
  const seq = ++statsSeq;
  try {
    const res = await fetch(`/stats?start_date=${isoDay(r.from)}&end_date=${isoDay(r.to)}`);
    const st = await res.json();
    if (seq !== statsSeq || !st.success) return;  // a newer range was chosen meanwhile
    renderConsistency(st.consistency);
    renderTiming(st.timing, st.workouts);
    renderMuscles(st.muscle_groups);
    renderGains(st.gains);
    renderCardio(st.cardio);
    renderFacts(st.facts);
  } catch (e) {
    console.error("stats", e);
  }
}

function dshort(iso) { return iso ? fmtShortY.format(parseDay(iso)) : "–"; }

function renderConsistency(c) {
  const t = c.weekly_target;
  const tiles = [
    [
      "Current streak", `${c.current_streak_weeks} week${c.current_streak_weeks === 1 ? "" : "s"}`,
      `weeks with ≥ ${t} workouts · longest ${c.longest_streak_weeks}` +
          (c.longest_streak ? ` (${dshort(c.longest_streak.from)} – ${dshort(c.longest_streak.to)})` : "")
    ],
    [
      "Workouts per week", nf.format(c.workouts_per_week),
      c.finished_weeks ? `${c.weeks_hitting_target} of ${c.finished_weeks} finished weeks hit ${t}` :
                         "no finished week in range"
    ],
    [
      "Days since last workout", c.days_since_last_workout ?? "–",
      c.last_workout ? `last: ${dshort(c.last_workout)}` : ""
    ],
    [
      "Longest break", c.longest_break ? `${c.longest_break.days} days` : "–",
      c.longest_break ? `${dshort(c.longest_break.from)} – ${dshort(c.longest_break.to)}` : "fewer than 2 workout days"
    ],
  ];
  $("#consistency").innerHTML = tiles
                                    .map(
                                        ([k, v, d]) => `<div class="tile"><div class="k">${k}</div><div class="v sm">${
                                            esc(v)}</div><div class="d">${esc(d)}</div></div>`)
                                    .join("");
}

function simpleBar(key, sel, labels, data, {horizontal = false, title = "", tip} = {}) {
  drawChart(key, sel, {
    type: "bar",
    data: {
      labels,
      datasets:
          [{data, backgroundColor: css("--series-1"), borderRadius: 4, borderSkipped: "start", maxBarThickness: 28}]
    },
    options: (() => {
      const o = baseOptions({tooltip: {mode: "index", callbacks: tip ? {label: tip} : {}}});
      o.indexAxis = horizontal ? "y" : "x";
      o.plugins.title =
          {display: !!title, text: title, color: css("--text-secondary"), align: "start", font: {weight: "normal"}};
      if (horizontal) {
        o.scales = {x: {...o.scales.y, beginAtZero: true}, y: {...o.scales.x, grid: {display: false}}};
      }
      return o;
    })(),
  });
}

function renderTiming(t, n) {
  $("#timing-note").textContent = n ? `Average start ${t.avg_start}, average length ${duration(t.avg_minutes || 0)}.` :
                                      "No workouts in this range.";
  simpleBar(
      "weekday", "#weekday-chart", Object.keys(t.by_weekday), Object.values(t.by_weekday),
      {title: "Workouts by weekday", tip: (c) => ` ${c.raw} workout${c.raw === 1 ? "" : "s"}`});
  const used = t.by_hour.map((v, h) => v ? h : null).filter((h) => h != null);
  const lo = used.length ? Math.max(0, Math.min(...used) - 1) : 5,
        hi = used.length ? Math.min(23, Math.max(...used) + 1) : 9;
  const hours = [];
  for (let h = lo; h <= hi; h++) hours.push(h);
  simpleBar(
      "hour", "#hour-chart", hours.map((h) => `${String(h).padStart(2, "0")}:00`), hours.map((h) => t.by_hour[h]),
      {title: "Start time", tip: (c) => ` ${c.raw} workout${c.raw === 1 ? "" : "s"}`});
  $("#timing-table").innerHTML = table(
      ["Workout", "Count", "Avg length"],
      t.per_workout.map((r) => [r.workout, nf.format(r.count), duration(r.avg_minutes)]), 1);
}

function renderMuscles(groups) {
  simpleBar("muscle", "#muscle-chart", groups.map((g) => g.group), groups.map((g) => g.sets_per_week), {
    horizontal: true,
    tip: (c) => ` ${nf.format(c.raw)} sets/week (${groups[c.dataIndex].sets} sets)`,
  });
  $("#muscle-table").innerHTML = table(
      ["Group", "Sets", "Per week", "Exercises"],
      groups.map((g) => [g.group, nf.format(g.sets), nf.format(g.sets_per_week), g.exercises.join(", ")]), 1);
}

function renderGains(gains) {
  if (!gains.length) {
    $("#gains").innerHTML =
        `<div class="empty">Needs at least two sessions of an exercise, done the same way, in this range.</div>`;
    return;
  }
  const rows = (list) => table(
      ["Exercise", "From", "To", "Change"], list.map((g) => {
        const cls = g.change_pct > 0 ? "up" : g.change_pct < 0 ? "down" : "flat";
        const arrow = g.change_pct > 0 ? "▲" : g.change_pct < 0 ? "▼" : "■";
        return {
          raw: true,
          cells: [
            `${esc(g.exercise)}<br><small class="muted">${
                esc([g.metric, g.format, `${g.sessions} sessions`].filter(Boolean).join(" · "))}</small>`,
            `${esc(g.first.value)}<br><small class="muted">${dshort(g.first.date)}${
                g.setup?.first ? ` · ${esc(g.setup.first)}` : ""}</small>`,
            `${esc(g.last.value)}<br><small class="muted">${dshort(g.last.date)}${
                g.setup?.last ? ` · ${esc(g.setup.last)}` : ""}</small>`,
            `<span class="${cls}">${arrow} ${g.change_pct > 0 ? "+" : ""}${nf.format(g.change_pct)}%</span>`,
          ]
        };
      }),
      3);
  const changed = gains.filter((g) => g.change_pct !== 0), flat = gains.filter((g) => g.change_pct === 0);
  $("#gains").innerHTML = (changed.length ? rows(changed) : `<div class="empty">No changes in this range.</div>`) +
      (flat.length ?
           `<details class="gains-flat"><summary>Show unchanged (${flat.length})</summary>${rows(flat)}</details>` :
           "");
}

function renderCardio(list) {
  if (!list.length) {
    $("#cardio").innerHTML = `<div class="empty">No cardio in this range.</div>`;
    return;
  }
  $("#cardio").innerHTML =
      list.map((c) => {
            const b = c.best_at_common_distance;
            return `<div class="muted small" style="margin:2px 0 0">${esc(c.exercise)} · ${c.sessions} sessions</div>
      <div class="kv">
        <div>Distance<b>${nf.format(c.total_km)} km</b></div>
        <div>Time<b>${esc(c.total_time || "–")}</b></div>
        <div>Avg pace<b>${esc(c.avg_pace || "–")}</b>/500 m</div>
        ${b ? `<div>Best ${nf.format(b.distance_km)} km<b>${esc(b.time)}</b>${dshort(b.date)}</div>` : ""}
      </div>
      ${
                c.first_pace ?
                    `<div class="muted small">Pace ${esc(c.first_pace)} → ${esc(c.last_pace)} /500 m (first → last ${
                        esc(dist(c.pace_trend_distance_km))} piece)</div>` :
                    ""}`;
          })
          .join("");
}

function renderFacts(f) {
  const cars = f.total_volume_kg / 1500;
  const items = [
    [
      "Total lifted", `${volumeText(f.total_volume_kg)}`,
      cars >= 1 ? `about ${nf.format(Math.round(cars))} cars (1.5 t each)` : ""
    ],
    ["Total reps", nf.format(f.total_reps), ""],
    [
      "Distance", `${nf.format(f.total_km)} km`, f.total_km >= 42.2 ? `${nf.format(f.total_km / 42.195)} marathons` : ""
    ],
    ["Time trained", `${nf.format(f.total_hours)} h`, ""],
    f.most_trained && ["Most trained", f.most_trained.exercise, `${f.most_trained.sessions} sessions`],
    f.heaviest_lift &&
        [
          "Heaviest lift", `${kg(f.heaviest_lift.weight)} × ${f.heaviest_lift.reps}`,
          `${f.heaviest_lift.exercise}, ${dshort(f.heaviest_lift.date)}`
        ],
    f.most_reps_in_a_set &&
        [
          "Most reps in a set", `${f.most_reps_in_a_set.reps}`,
          `${f.most_reps_in_a_set.exercise}, ${dshort(f.most_reps_in_a_set.date)}`
        ],
    f.longest_workout &&
        [
          "Longest workout", duration(f.longest_workout.minutes),
          `${f.longest_workout.workout}, ${dshort(f.longest_workout.date)}`
        ],
  ].filter(Boolean);
  $("#facts").innerHTML = items
                              .map(
                                  ([k, v, sub]) => `<li><span class="k">${esc(k)}</span><span class="v">${esc(v)}${
                                      sub ? `<small>${esc(sub)}</small>` : ""}</span></li>`)
                              .join("");
}

function totals(ws) {
  const t =
      {workouts: ws.length, days: new Set(ws.map((w) => isoDay(w.date))).size, sets: 0, volume: 0, minutes: 0, prs: 0};
  for (const w of ws) {
    t.sets += w.sets;
    t.volume += w.volume;
    t.minutes += w.minutes;
    t.prs += (state.prEvents.get(w.start) || []).length;
  }
  return t;
}

function renderTiles(ws, prevWs, r) {
  const t = totals(ws), p = prevWs ? totals(prevWs) : null;
  const delta = (k, fmt) => {
    if (!p) return "";
    const d = t[k] - p[k];
    if (!p[k] && !t[k]) return `<div class="d">same as previous ${r.days} days</div>`;
    const sign = d > 0 ? "+" : d < 0 ? "−" : "±";
    return `<div class="d">${sign}${fmt(Math.abs(d))} vs previous ${r.days} days</div>`;
  };
  const n = (v) => nf.format(v);
  const tiles = [
    ["Workouts", n(t.workouts), delta("workouts", n)],
    ["Training days", n(t.days), delta("days", n)],
    ["Working sets", n(t.sets), delta("sets", n)],
    ["Volume", volumeText(t.volume), delta("volume", volumeText)],
    ["Time trained", duration(t.minutes), delta("minutes", duration)],
    ["New records", n(t.prs), ""],
  ];
  $("#tiles").innerHTML =
      tiles.map(([k, v, d]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div>${d}</div>`)
          .join("");
}

function renderHeatmap(r) {
  const end = r.to > midnight(new Date()) ? r.to : midnight(new Date());
  const lastMonday = mondayOf(end);
  const first = addDays(lastMonday, -52 * 7);
  const perDay = new Map();
  for (const w of state.workouts) {
    if (w.start < first.getTime()) continue;
    const k = isoDay(w.date);
    const d = perDay.get(k) || {sets: 0, names: [], starts: []};
    d.sets += w.sets || 1;
    d.names.push(w.name);
    d.starts.push(w.start);
    perDay.set(k, d);
  }
  const max = Math.max(1, ...[...perDay.values()].map((d) => d.sets));
  const today = midnight(new Date());
  let html = `<div class="hm"><div></div>` +
      ["Mon", "", "Wed", "", "Fri", "", "Sun"].map((d) => `<div class="wd">${d}</div>`).join("");
  let lastMonth = -1;
  for (let wk = first; wk <= lastMonday; wk = addDays(wk, 7)) {
    const sun = addDays(wk, 6);
    const label = sun.getMonth() !== lastMonth ? fmtMonth.format(sun) : "";
    if (label) lastMonth = sun.getMonth();
    html += `<div class="mon">${label}</div>`;
    for (let i = 0; i < 7; i++) {
      const d = addDays(wk, i), k = isoDay(d), v = perDay.get(k);
      const level = v ? Math.min(4, Math.ceil((4 * v.sets) / max)) : 0;
      const cls = [
        "day", level ? `l${level}` : "", v ? "has" : "", d > today ? "future" : "", inRange(d.getTime(), r) ? "" : "out"
      ].join(" ");
      html += `<div class="${cls}" data-day="${k}"></div>`;
    }
  }
  html += `</div><div class="legend">Less <span class="day" style="background:var(--heat-0)"></span>` +
      [1, 2, 3, 4].map((l) => `<span class="day" style="background:var(--heat-${l})"></span>`).join("") + ` More</div>`;
  const el = $("#heatmap");
  el.innerHTML = html;
  el.onmousemove = (ev) => {
    const cell = ev.target.closest(".day[data-day]");
    if (!cell) return hideTip();
    const d = parseDay(cell.dataset.day), v = perDay.get(cell.dataset.day);
    showTip(
        ev,
        `<b>${esc(fmtDay.format(d))}</b><br>` +
            (v ? `${v.names.map(esc).join("<br>")}<br>${v.sets} working sets` : "Rest day"));
  };
  el.onmouseleave = hideTip;
  el.onclick = (ev) => {
    const cell = ev.target.closest(".day.has");
    if (!cell) return;
    const v = perDay.get(cell.dataset.day);
    if (!inRange(v.starts[0], state.range)) {  // jump the range to that day's month
      const d = parseDay(cell.dataset.day);
      const from = new Date(d.getFullYear(), d.getMonth(), 1), to = new Date(d.getFullYear(), d.getMonth() + 1, 0);
      setRange({mode: "custom", from: isoDay(from), to: isoDay(to)});
    }
    showWorkout(v.starts[0]);
  };
}

function bucketing(r) {
  if (r.days <= 31)
    return {
      key: (d) => isoDay(d),
      step: (d) => addDays(d, 1),
      start: (d) => midnight(d),
      label: (d) => fmtShort.format(d),
      unit: "day"
    };
  if (r.days <= 200)
    return {
      key: (d) => isoDay(mondayOf(d)),
      step: (d) => addDays(d, 7),
      start: mondayOf,
      label: (d) => `w/c ${fmtShort.format(d)}`,
      unit: "week"
    };
  return {
    key: (d) => `${d.getFullYear()}-${d.getMonth()}`,
    step: (d) => new Date(d.getFullYear(), d.getMonth() + 1, 1),
    start: (d) => new Date(d.getFullYear(), d.getMonth(), 1),
    label: (d) => fmtMonthY.format(d),
    unit: "month",
  };
}

function seriesNames(ws) {
  // series in fixed slot order; names in "Other" slot are merged
  const out = new Map();
  for (const w of ws) {
    const v = state.colorOf.get(w.name);
    const label = v === "--series-other" ? "Other" : w.name;
    out.set(label, v);
  }
  return [...out.entries()].sort((a, b) => a[1].localeCompare(b[1]));
}

function renderVolume(ws, r) {
  const b = bucketing(r);
  const buckets = [];
  for (let d = b.start(r.from); d <= r.to; d = b.step(d)) buckets.push({key: b.key(d), label: b.label(d), by: {}});
  const idx = new Map(buckets.map((x, i) => [x.key, i]));
  for (const w of ws) {
    const i = idx.get(b.key(w.date));
    if (i == null) continue;
    const label = state.colorOf.get(w.name) === "--series-other" ? "Other" : w.name;
    buckets[i].by[label] = (buckets[i].by[label] || 0) + w.volume;
  }
  const series = seriesNames(ws);
  const surface = css("--surface-1");
  const datasets = series.map(([name, v]) => ({
                                label: name,
                                data: buckets.map((x) => Math.round(x.by[name] || 0)),
                                backgroundColor: css(v),
                                borderColor: surface,
                                borderWidth: {top: 2},  // 2px surface gap between stacked segments
                                borderSkipped: "start",
                                borderRadius: 4,  // a number: only the outer end of the stack is rounded
                                maxBarThickness: 36,
                              }));
  $("#volume-empty").hidden = ws.length > 0;
  drawChart("volume", "#volume-chart", {
    type: "bar",
    data: {labels: buckets.map((x) => x.label), datasets},
    options: baseOptions({
      stacked: true,
      yTitle: "kg",
      legend: series.length > 1,
      tooltip: {
        mode: "index",
        filter: (c) => c.raw > 0,
        callbacks: {
          label: (c) => ` ${c.dataset.label}: ${nf.format(c.raw)} kg`,
          footer: (items) => `Total: ${nf.format(items.reduce((a, c) => a + c.raw, 0))} kg`,
        }
      },
    }),
  });
  $("#volume-table").innerHTML = table(
      [b.unit[0].toUpperCase() + b.unit.slice(1), ...series.map((s) => s[0]), "Total"],
      buckets.filter((x) => Object.keys(x.by).length).map((x) => {
        const vals = series.map(([n]) => Math.round(x.by[n] || 0));
        return [x.label, ...vals.map((v) => nf.format(v)), nf.format(vals.reduce((a, c) => a + c, 0))];
      }),
      1);
}

function renderExerciseOptions(ws) {
  const sel = $("#exercise");
  const count = new Map();
  for (const w of ws)
    for (const x of w.exercises) count.set(x.name, (count.get(x.name) || 0) + 1);
  const all = [...state.sessions.keys()];
  // exercises in the range first (most frequent first), then the rest
  const inR = [...count.entries()]
                  .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
                  .map((e) => e[0])
                  .filter((n) => state.sessions.has(n));
  const rest = all.filter((n) => !count.has(n)).sort();
  const prevValue = sel.value;
  sel.innerHTML = (inR.length ? `<optgroup label="In this range">${inR.map(opt).join("")}</optgroup>` : "") +
      (rest.length ? `<optgroup label="Other exercises">${rest.map(opt).join("")}</optgroup>` : "");
  function opt(n) { return `<option value="${esc(n)}">${esc(n)}</option>`; }
  const preferred = inR.find((n) => state.kinds.get(n) === "weighted") || inR[0] || all[0];
  sel.value = all.includes(prevValue) && state.exerciseChosen ? prevValue : preferred || "";
}

function renderProgress(r) {
  const name = $("#exercise").value;
  const kind = state.kinds.get(name);
  const all = state.sessions.get(name) || [];
  let list = all.filter((s) => inRange(s.start, r));
  let note = "";
  if (list.length < 3 && all.length > list.length) {
    const n = list.length;
    list = all.slice(-10);
    note = `${n ? `Only ${n} session${n === 1 ? "" : "s"}` : "No sessions"} in this range: showing the last ${
        list.length}.`;
  }
  // cardio: the time for your most common distance (pace is only comparable at equal distance)
  const common = kind === "cardio" ? [...distanceKeys(all).entries()].sort((a, b) => b[1] - a[1])[0]?.[0] : null;
  const commonLabel = common ? `${dist(+common.slice(1) / 1000)} time` : "";
  const defs = {
    weighted: [["Heaviest set", "topWeight", "--series-1"], ["Est. 1RM", "e1rm", "--series-2"]],
    bodyweight: [["Most reps", "maxReps", "--series-1"]],
    timed: [["Longest", "maxSec", "--series-1"]],
    carry: [["Longest distance", "maxM", "--series-1"]],
    cardio: common ? [[commonLabel, common, "--series-1"]] : [],
  }[kind] ||
      [];
  if (common)
    note = (note ? note + " " : "") + `${commonLabel.replace(" time", "")} pieces only (your most common distance).`;
  const recDefs = state.defsByName.get(name) || [];
  const yFmt = kind === "timed" || kind === "cardio" ? clock : (v) => nf.format(v);
  const unit = {weighted: "kg", bodyweight: "reps", timed: "min:sec", carry: "m", cardio: "min:sec (faster ↑)"}[kind] ||
      "";
  const surface = css("--surface-1");
  const dense = list.length > 30;  // many sessions: points only on hover
  const datasets = defs.map(([label, key, color]) => ({
                              label,
                              data: list.filter((s) => s[key] != null).map((s) => ({x: s.start, y: s[key], s})),
                              borderColor: css(color),
                              backgroundColor: css(color),
                              borderWidth: 2,
                              pointRadius: dense ? 0 : 4,
                              pointHoverRadius: 6,
                              pointBorderColor: surface,
                              pointBorderWidth: 2,
                              tension: 0,
                            }));
  if (kind === "weighted") note = (note ? note + " " : "") + "Est. 1RM uses Epley (sets of up to 12 reps).";
  $("#progress-note").textContent = note || (list.length ? "" : "No sessions.");
  drawChart("progress", "#progress-chart", {
    type: "line",
    data: {datasets},
    options: baseOptions({
      xTime: true,
      xMin: list.length ? list[0].start : undefined,
      xMax: list.length ? list[list.length - 1].start : undefined,
      yTitle: unit,
      yFmt,
      reverseY: kind === "cardio",
      legend: datasets.length > 1,
      tooltip: {
        mode: "nearest",
        intersect: false,
        callbacks: {
          title: (items) =>
              items.length ? `${fmtDay.format(new Date(items[0].raw.x))} · ${items[0].raw.s.workout.name}` : "",
          label: (c) => ` ${c.dataset.label}: ${
              (recDefs.find((d) => d.key === defsKey(c.dataset.label))?.show ?? CHART_SHOW[defsKey(c.dataset.label)])
                  ?.(c.raw.s) ??
              yFmt(c.raw.y)}`,
        }
      },
    }),
  });
  function defsKey(label) { return defs.find((d) => d[0] === label)?.[1]; }
  $("#progress-table").innerHTML = table(
      ["Date", "Workout", ...defs.map((d) => d[0])],
      [...list].reverse().map(
          (s) =>
              [fmtShortY.format(new Date(s.start)), s.workout.name,
               ...defs.map(
                   ([, key]) => s[key] == null ?
                       "–" :
                       ((recDefs.find((d) => d.key === key)?.show ?? CHART_SHOW[key])?.(s) ?? yFmt(s[key])))]),
      2);
}

function renderRecords(r) {
  const newIn = (rec) => inRange(rec.start, r) &&
      (state.prEvents.get(rec.start) || []).some((e) => e.exercise === rec.exercise && e.label === rec.label);
  const nNew = [...state.prEvents.entries()].filter(([t]) => inRange(t, r)).reduce((a, [, ev]) => a + ev.length, 0);
  $("#pr-note").textContent = `All-time bests from working sets. ${
      nNew ? `${nNew} new record${nNew === 1 ? "" : "s"} set in this range (bold).` : "No new records in this range."}`;
  $("#pr-table").innerHTML = table(
      ["Exercise", "Record", "Best", "Date"],
      state.records.map((rec) => ({
                          cells: [
                            esc(rec.exercise) + (newIn(rec) ? "<span class=\"badge\">NEW</span>" : ""), esc(rec.label),
                            esc(rec.display), fmtShortY.format(new Date(rec.start))
                          ],
                          cls: newIn(rec) ? "new" : "",
                          raw: true,
                        })),
      2);
}

function setsText(x) {
  const work = x.sets.filter((s) => !s.warmup), warm = x.sets.filter((s) => s.warmup);
  const one = (s) => {
    const f = s.fail ? " ✕" : "", hr = s.hr ? `, ${nf.format(s.hr)} bpm` : "";
    if (s.kind === "cardio")
      return `${dist(s.km)}${s.sec ? ` in ${clock(s.sec)} (${clock(s.sec / (s.km * 2))} /500 m)` : ""}${hr}${f}`;
    if (s.kind === "carry") return `${kg(s.weight)} × ${nf.format(s.m)} m${f}`;
    if (s.kind === "timed") return `${clock(s.sec)}${s.extra ? ` +${kg(s.extra)}` : ""}${hr}${f}`;
    if (s.kind === "bodyweight") return `${s.reps ?? "?"}${s.extra ? ` +${kg(s.extra)}` : ""}${f}`;
    return `${s.weight != null ? kg(s.weight) : "?"} × ${s.reps ?? "?"}${f}`;
  };
  // collapse runs of identical sets: "3 × 8 @ 23.5 kg"
  const runs = [];
  for (const s of work) {
    const t = one(s), last = runs[runs.length - 1];
    if (last && last.t === t) last.n++;
    else runs.push({t, n: 1, s});
  }
  const runText = ({t, n, s}) => {
    if (n === 1) return s.kind === "bodyweight" ? `${t} reps` : t;
    if (s.kind === "weighted")
      return `${n} × ${s.reps ?? "?"} @ ${s.weight != null ? kg(s.weight) : "?"}${s.fail ? " ✕" : ""}`;
    if (s.kind === "carry") return `${n} × ${nf.format(s.m)} m @ ${kg(s.weight)}${s.fail ? " ✕" : ""}`;
    if (s.kind === "bodyweight") return `${n} × ${t}${s.extra ? "" : " reps"}`;
    return `${n} × ${t}`;
  };
  return {
    work: runs.map(runText).join(" · "),
    warm: warm.length ? `Warm-up: ${warm.map(one).join(", ")}` : "",
    notes: [...new Set(x.sets.map((s) => s.comment).filter(Boolean))],
  };
}

function renderWorkouts(ws) {
  const list = [...ws].reverse();
  const shown = list.slice(0, state.listShown);
  $("#workouts").innerHTML =
      shown.length ? shown.map(workoutCard).join("") : `<div class="empty">No workouts in this range.</div>`;
  const more = $("#more-btn");
  more.hidden = list.length <= shown.length;
  more.textContent = `Show more (${list.length - shown.length} left)`;
}

function workoutCard(w) {
  const prs = state.prEvents.get(w.start) || [];
  const prByEx = new Map();
  for (const p of prs) prByEx.set(p.exercise, [...(prByEx.get(p.exercise) || []), `${p.label}: ${p.display}`]);
  const chips = [
    w.minutes ? duration(w.minutes) : null,
    `${w.sets} sets`,
    w.volume ? volumeText(w.volume) : null,
    prs.length ? `${prs.length} PR${prs.length > 1 ? "s" : ""}` : null,
  ].filter(Boolean);
  const badge = (name) => {
    const pr = prByEx.get(name), sw = w.swapped && w.swapped[name];
    return (pr ? `<span class="badge" title="${esc(pr.join("\n"))}">PR</span>` : "") +
        (sw ? `<span class="swapped" title="${
                  sw.kept ? "Swapped in for good" :
                            "Swapped in for this workout only"}">instead of ${esc(sw.from)}</span>` :
              "") +
        (w.setup?.[name] ?
             `<span class="swapped" title="How the equipment was set up">${esc(setupText(w.setup[name]))}</span>` :
             "");
  };
  const exs = w.blocks
                  .map((b) => {
                    if (b.type === "circuit") return circuitHtml(b, badge);
                    const x = b.x, t = setsText(x);
                    return `<div class="ex">${bodyFig.nameButton(x.name)}${badge(x.name)}` +
                        (t.work ? `<div class="sets">${esc(t.work)}</div>` : "") +
                        (t.warm ? `<div class="warm">${esc(t.warm)}</div>` : "") +
                        t.notes.map((n) => `<div class="note">“${esc(n)}”</div>`).join("") + `</div>`;
                  })
                  .join("");
  const end = w.end && w.end > w.start ? `–${fmtTime.format(new Date(w.end))}` : "";
  return `<article class="workout" id="w-${w.start}">
    <div class="plan-card-head"><h3>${esc(w.name)}</h3>
      <button class="link-btn" type="button" data-plan-from="${
      w.start}" title="Make a workout of this to do again">Save as my workout</button></div>
    <div class="when">${esc(fmtDay.format(w.date))} · ${fmtTime.format(w.date)}${end}</div>
    <div class="chips">${chips.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}</div>
    ${w.comment ? `<div class="comment">“${esc(w.comment)}”</div>` : ""}
    ${exs}${bodyFig.placeholder(`/workouts/${w.start}`)}</article>`;
}

function circuitHtml(b, badge) {
  const names = [];
  for (const r of b.rounds)
    for (const {name} of r)
      if (!names.includes(name)) names.push(name);
  const rows = names
                   .map((name) => {
                     const vals = b.rounds.map((r) => {
                       const sets = r.filter((e) => e.name === name).map((e) => e.set);
                       return sets.length ? setsText({name, sets, kind: majorityKind(sets)}).work : "–";
                     });
                     const same = vals.every((v) => v === vals[0]);
                     const text = same && vals.length > 1 ? `${vals[0]}, each round` :
                                                            vals.map((v, i) => `R${i + 1} ${v}`).join(" · ");
                     return `<li>${bodyFig.nameButton(name)}${badge(name)}<div class="sets">${esc(text)}</div></li>`;
                   })
                   .join("");
  const n = b.rounds.length;
  const t = specialTiming(b);
  const chips = [
    `${n} round${n === 1 ? "" : "s"}`, t && `every ${clock(t.interval)}`, t && `${clock(t.duration)} total`
  ].filter(Boolean);
  return `<div class="ex circuit"><span class="name">${esc(specialLabel(b.special))}</span>
    ${chips.map((c) => `<span class="chip">${esc(c)}</span>`).join("")}<ol>${rows}</ol></div>`;
}

function specialLabel(special) {
  return {round: "Circuit", emom: "EMOM"}[special] || special.charAt(0).toUpperCase() + special.slice(1);
}

// EMOM: the export has no interval, but the app ticks the sets off on a fixed clock, so a steady
// gap between check-offs is the interval. Only shown when every gap agrees within a second.
function specialTiming(b) {
  if (b.special !== "emom") return null;
  const ts = b.rounds.flat().map((e) => e.set.checked).filter((t) => typeof t === "number");
  if (ts.length < 3) return null;
  const gaps = ts.slice(1).map((t, i) => (t - ts[i]) / 1000);
  const interval = [...gaps].sort((a, c) => a - c)[Math.floor(gaps.length / 2)];
  if (interval <= 0 || gaps.some((g) => Math.abs(g - interval) > 1)) return null;
  return {interval, duration: interval * ts.length};
}

function showWorkout(start) {
  const list = state.workouts.filter((w) => inRange(w.start, state.range)).reverse();
  const i = list.findIndex((w) => w.start === start);
  if (i >= state.listShown) {
    state.listShown = i + 1;
    renderWorkouts(list.slice().reverse());
  }
  const el = document.getElementById(`w-${start}`);
  if (!el) return;
  el.scrollIntoView({behavior: "smooth", block: "start"});
  el.classList.add("flash");
  setTimeout(() => el.classList.remove("flash"), 1600);
}

// ---------- chart helpers ----------

function table(head, rows, numFrom = 99) {
  const cell = (v, i, tag) => `<${tag}${i >= numFrom ? " class=\"num\"" : ""}>${v}</${tag}>`;
  return `<table><thead><tr>${head.map((h, i) => cell(esc(h), i, "th")).join("")}</tr></thead><tbody>` +
      rows.map((r) => {
            const cells = Array.isArray(r) ? r.map(esc) : r.cells;
            return `<tr${r.cls ? ` class="${r.cls}"` : ""}>${cells.map((v, i) => cell(v, i, "td")).join("")}</tr>`;
          })
          .join("") +
      `</tbody></table>`;
}

function baseOptions(o) {
  const text = css("--text-secondary"), grid = css("--grid");
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: {mode: o.tooltip?.mode || "index", intersect: false},
    plugins: {
      legend: {
        display: !!o.legend,
        position: "bottom",
        labels: {color: text, boxWidth: 12, boxHeight: 12, usePointStyle: false}
      },
      tooltip: {
        ...o.tooltip,
        backgroundColor: css("--surface-1"),
        titleColor: css("--text-primary"),
        bodyColor: css("--text-primary"),
        footerColor: css("--text-primary"),
        borderColor: css("--border"),
        borderWidth: 1,
        padding: 8,
        boxPadding: 4,
      },
    },
    scales: {
      x: o.xTime ? {
        type: "linear",
        min: o.xMin,
        max: o.xMax,
        grid: {display: false},
        border: {color: grid},
        ticks: {color: text, maxTicksLimit: 6, callback: (v) => fmtShortY.format(new Date(v))},
      } :
                   {
                     stacked: o.stacked,
                     grid: {display: false},
                     border: {color: grid},
                     ticks: {color: text, maxRotation: 0, autoSkipPadding: 12}
                   },
      y: {
        stacked: o.stacked,
        beginAtZero: !o.xTime,
        reverse: !!o.reverseY,
        grid: {color: grid},
        border: {display: false},
        title: {display: !!o.yTitle, text: o.yTitle, color: text},
        ticks: {color: text, maxTicksLimit: 6, callback: o.yFmt || ((v) => nf.format(v))},
      },
    },
  };
}

function drawChart(key, sel, config) {
  if (typeof Chart === "undefined") return;
  state.charts[key]?.destroy();
  state.charts[key] = new Chart($(sel), config);
}

function showTip(ev, html) {
  const tip = $("#tooltip");
  tip.innerHTML = html;
  tip.hidden = false;
  const x = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  const y =
      ev.clientY + 14 + tip.offsetHeight > window.innerHeight ? ev.clientY - tip.offsetHeight - 10 : ev.clientY + 14;
  tip.style.left = `${x}px`;
  tip.style.top = `${y}px`;
}
function hideTip() { $("#tooltip").hidden = true; }

// ---------- range controls ----------

function setRange(sel) {
  state.rangeSel = sel;
  state.listShown = LIST_PAGE;
  $("#range").value = sel.mode;
  $("#custom").hidden = sel.mode !== "custom";
  if (sel.mode === "custom") {
    $("#from").value = sel.from;
    $("#to").value = sel.to;
  }
  writeRangeToUrl(sel);
  render();
}

function initControls() {
  $("#range").onchange = (e) => {
    const mode = e.target.value;
    if (mode === "custom") {
      const r = state.range;
      setRange({mode, from: isoDay(r.from), to: isoDay(r.to)});
    } else setRange({mode});
  };
  const custom = () => {
    if ($("#from").value && $("#to").value) setRange({mode: "custom", from: $("#from").value, to: $("#to").value});
  };
  $("#from").onchange = custom;
  $("#to").onchange = custom;
  $("#exercise").onchange = () => {
    state.exerciseChosen = true;
    renderProgress(state.range);
  };
  $("#more-btn").onclick = () => {
    state.listShown += LIST_PAGE;
    renderWorkouts(state.workouts.filter((w) => inRange(w.start, state.range)));
  };
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => state.workouts.length && render());
}

// ---------- data ----------

async function loadData() {
  const res = await fetch("/data?all=true");
  const j = await res.json();
  if (!j.success) throw new Error(j.error || `HTTP ${res.status}`);
  state.volumeFactors = j.volume_factors || {};
  state.workouts = buildWorkouts(j.entries);
  const rec = buildRecords(state.workouts);
  Object.assign(state, {
    sessions: rec.sessions,
    kinds: rec.kinds,
    records: rec.records,
    prEvents: rec.prEvents,
    defsByName: rec.defsByName
  });
  state.colorOf = assignColors(state.workouts);
  $("#loading").hidden = true;
  render();
}

function showMessage(text, ok) {
  const m = $("#message");
  m.textContent = text;
  m.className = `message ${ok ? "ok" : "err"}`;
  m.hidden = false;
  clearTimeout(state.msgTimer);
  if (ok)
    state.msgTimer = setTimeout(() => {
      m.hidden = true;
    }, 15000);
}

async function main() {
  initControls();
  const sel = readRangeFromUrl();
  state.rangeSel = sel;
  $("#range").value = sel.mode;
  $("#custom").hidden = sel.mode !== "custom";
  if (sel.mode === "custom") {
    $("#from").value = sel.from;
    $("#to").value = sel.to;
  }
  try {
    await loadData();
  } catch (e) {
    $("#loading").textContent = `Could not load data: ${e.message}`;
  }
}

main();
