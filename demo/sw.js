"use strict";
/* The example's service worker: answers the web page's requests as the backend would, from the files
   made by build.py. Everything that would change something is refused. */

const VERSION = "__VERSION__";
const BASE = new URL("./", self.location).pathname;
const ROWING = "Rowing (Machine)";

const files = {};
function file(name) {
  files[name] = files[name] || fetch(`${BASE}${name}?v=${VERSION}`).then((r) => {
    if (!r.ok) throw new Error(`${name}: HTTP ${r.status}`);
    return r.json();
  });
  files[name].catch(() => delete files[name]);
  return files[name];
}

const json = (value, status = 200) =>
    new Response(JSON.stringify(value), {status, headers: {"Content-Type": "application/json"}});
const missing = () => json({error: "This is not in the example."}, 404);

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== self.location.origin) return;
  if (e.request.mode === "navigate") {
    if (url.pathname === BASE || url.pathname === `${BASE}index.html`)
      e.respondWith(fetch(`${BASE}page.html?v=${VERSION}`));
    return;
  }
  if (BASE !== "/" && url.pathname.startsWith(BASE)) return;  // the example's own files
  if (BASE === "/" && /^\/(static\/|(demo\.js|favicon\.ico)$)/.test(url.pathname)) return;
  e.respondWith(answer(e.request, url).catch((x) => json({error: x.message}, 500)));
});

async function answer(request, url) {
  const path = decodeURIComponent(url.pathname), q = url.searchParams;
  if (request.method === "POST" && path === "/lucky") return json(await lucky(await request.json()));
  if (request.method !== "GET") return json({error: "this is an example, where nothing can be changed."}, 403);
  if (path.startsWith("/static/")) return fetch(`${BASE}${path.slice(1)}?v=${VERSION}`);
  if (path === "/data") return json(await file("data.json"));
  if (path === "/exercises") return json(await file("exercises.json"));
  if (path === "/body.svg") {
    const list = (k) => (q.get(k) || "").split(",").filter(Boolean);
    return figure(list("primary"), list("secondary"), q.get("kind"), q.get("theme"));
  }

  const {answers} = await file("answers.json");
  if (path === "/exercises/history") {
    const name = q.get("name"), all = answers[`${path}?name=${encodeName(name)}`];
    return json({exercise: name, sessions: all ? all.sessions.slice(0, +(q.get("limit") || 3)) : []});
  }
  if (path === "/stats" || path === "/body/period") {
    const found = period(answers, path, q.get("start_date"), q.get("end_date"));
    return found ? json(found) : missing();
  }
  let m = path.match(/^\/(workouts|templates)\/([^/]+)\/body\.svg$/);
  if (m) {
    const k = answers[`/${m[1]}/${m[2]}/muscles`]?.[q.get("kind") || "strength"];
    return k ? figure(k.primary, k.secondary, q.get("kind"), q.get("theme")) : missing();
  }
  const same = answers[url.pathname + url.search];
  if (same) return json(same);
  m = path.match(/^\/exercises\/(.+?)(\/body\.svg)?$/);
  if (m) {
    const e = (await file("exercises.json")).exercises.find((x) => x.name === m[1] || x.id === m[1]);
    if (!e) return missing();
    return m[2] ? figure(e.primary_muscles, e.secondary_muscles, e.type, q.get("theme")) : json(e);
  }
  return missing();
}

// As Python's quote() writes it, which the names in answers.json were written with.
const encodeName = (s) =>
    encodeURIComponent(s).replace(/[!'()*]/g, (c) => `%${c.charCodeAt(0).toString(16).toUpperCase()}`);

// The answer for a period. Far from UTC the first workout can be on the day before or after.
function period(answers, path, start, end) {
  const exact = answers[`${path}?start_date=${start}&end_date=${end}`];
  if (exact) return exact;
  for (const n of [-1, 1]) {
    const day = new Date(new Date(`${start}T00:00:00Z`).getTime() + n * 86400000).toISOString().slice(0, 10);
    const near = answers[`${path}?start_date=${day}&end_date=${end}`];
    if (near) return near;
  }
  return null;
}

// ---------- the body figure (as backend/body.py draws it) ----------

const xml = (s) => s.replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;"}[c]));

async function figure(primary, secondary, kind, theme) {
  const {shapes, regions, themes} = await file("body.json");
  const t = themes[theme] || themes.light, [strong, light] = t[kind === "cardio" ? "cardio" : "strength"];
  const still = ["head", "hair", "hands", "feet", "ankles", "knees"];
  const level = {};
  for (const [role, muscles] of [["light", secondary], ["strong", primary]])
    for (const m of muscles)
      for (const [view, region] of regions[m] || []) level[`${view} ${region}`] = role;
  const [w, h] = shapes.viewbox_side;
  const parts = [`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${2 * w} ${h}" role="img" aria-label="${
      xml(`Primary: ${primary.join(", ") || "none"}`)}">
<!-- body figure: react-muscle-highlighter, MIT License, Copyright (c) 2024 My Muscle Contributors -->`];
  for (const view of ["front", "back"]) {
    parts.push(`<path d="${shapes.outline[view]}" fill="${t.body}" stroke="${t.outline}" stroke-width="3"/>`);
    for (const [region, paths] of Object.entries(shapes[view])) {
      const on = level[`${view} ${region}`];
      const fill = on === "strong" ? strong : on === "light" ? light : still.includes(region) ? t.other : t.muscle;
      parts.push(`<g fill="${fill}">${paths.map((d) => `<path d="${d}"/>`).join("")}</g>`);
    }
  }
  return new Response(`${parts.join("")}</svg>`, {headers: {"Content-Type": "image/svg+xml"}});
}

// ---------- "I feel lucky" ----------

// One of the workouts the backend made beforehand. Replace: one of those too, with the kept exercises and
// one more from the others.
async function lucky(req) {
  const all = (await file("answers.json")).lucky;
  const any = (list) => list[Math.floor(Math.random() * list.length)];
  const step = Math.round(req.familiarity / 20) * 20;
  const fit = all.filter((v) => v.params.count === req.count && v.params.familiarity === step);
  if (!req.keep) return any(fit);

  const parts = new Map();  // exercise -> its pick and block
  for (const v of [...all, ...fit])
    for (const p of v.picks)
      parts.set(p.exercise, {pick: p, block: v.blocks.find((b) => b.exercises[0].exercise === p.exercise)});
  const names = [...req.keep];
  if (names.length < req.count) {
    const out = new Set([...names, ...(req.exclude || [])]);
    const free = (list) => [...new Set(list.flatMap((v) => v.picks.map((p) => p.exercise)))].filter((n) => !out.has(n));
    const more = free(fit).length ? free(fit) : free(all);
    if (more.length) names.push(any(more));
  }
  const rows = all.filter((v) => v.rowing);
  const row = rows.find((v) => v.rowing.distance_km === req.rowing_km) ||
      any(rows.filter((v) => !(req.avoid_rowing_km || []).includes(v.rowing.distance_km))) || rows[0];
  const chosen = names.map((n) => parts.get(n)).filter(Boolean);
  const lib = (await file("exercises.json")).exercises.filter((e) => names.includes(e.name));
  const primary = [...new Set(lib.flatMap((e) => e.primary_muscles))].sort();
  const secondary = [...new Set(lib.flatMap((e) => e.secondary_muscles))].filter((m) => !primary.includes(m)).sort();
  return {
    ...row,
    picks: chosen.map((c) => c.pick),
    blocks: [row.blocks.find((b) => b.exercises[0].exercise === ROWING), ...chosen.map((c) => c.block)],
    muscles: {
      ...row.muscles,
      primary,
      secondary,
      body: `/body.svg?${new URLSearchParams({primary: primary.join(), secondary: secondary.join(), kind: "strength"})}`
    },
  };
}
