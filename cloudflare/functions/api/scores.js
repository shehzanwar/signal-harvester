// GET /api/scores - live scores for followed teams while one of them is playing,
// and a catch-up for a match that ended without anyone reading its result.
//
// The morning's data/scores.json (uploaded with the site) says which matches
// there are, so a caller can ask for nothing else. Whatever happens, at most one
// request goes to a score source every 5 minutes: the slot is claimed in D1, so
// two phones or two copies of this function cannot both take it. The keys are
// Pages secrets and never leave this function.

const SLOT_MS = 5 * 60 * 1000;
const HOUR = 60 * 60 * 1000;
// How long after kick-off a match can still be going, or its delayed result arriving.
const WINDOW = { "football-data": 3.5 * HOUR, nba: 4 * HOUR, nfl: 5 * HOUR };
const EARLY = 5 * 60 * 1000;
// A missed result can be asked for until the card goes, a day after kick-off.
const CATCH_UP = 24 * HOUR;

const TABLE =
  "CREATE TABLE IF NOT EXISTS score_cache (key TEXT PRIMARY KEY, at INTEGER NOT NULL, body TEXT)";

const json = (body) => Response.json(body, { headers: { "Cache-Control": "no-store" } });
const z = (ms) => new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
const nextDay = (day, by) => z(Date.parse(`${day}T00:00:00Z`) + by * 24 * HOUR).slice(0, 10);
const unique = (list) => [...new Set(list)];

// ── one adapter per source: the request, and how to read the answer ───────────

const FOOTBALL_LIVE = new Set(["IN_PLAY", "PAUSED", "LIVE", "EXTRA_TIME", "PENALTY_SHOOTOUT"]);
const FOOTBALL_DETAIL = {
  PAUSED: "Half time", EXTRA_TIME: "Extra time", PENALTY_SHOOTOUT: "Penalties",
  POSTPONED: "Postponed", CANCELLED: "Cancelled", SUSPENDED: "Suspended",
};
const OFF = new Set(["postponed", "canceled", "suspended", "abandoned"]);

export function footballUpdate(row) {
  const raw = row.status;
  const status = FOOTBALL_LIVE.has(raw) ? "live"
    : raw === "FINISHED" || raw === "AWARDED" ? "finished"
    : raw === "POSTPONED" || raw === "CANCELLED" || raw === "SUSPENDED" ? "off"
    : "scheduled";
  const full = row.score?.fullTime ?? {};
  return {
    status, detail: FOOTBALL_DETAIL[raw] ?? "",
    home_score: full.home ?? null, away_score: full.away ?? null,
  };
}

export function ballUpdate(row) {
  const state = row.status_state || "";
  const text = row.status || "";
  const status = state === "in_progress" ? "live"
    : state === "final" || (!state && text.startsWith("Final")) ? "finished"
    : OFF.has(state) ? "off"
    : "scheduled";
  const played = status === "live" || status === "finished";
  const title = state.charAt(0).toUpperCase() + state.slice(1);
  return {
    status, detail: status === "live" ? text : status === "off" ? title : "",
    home_score: played ? row.home_team_score : null,
    away_score: played ? row.visitor_team_score : null,
  };
}

function ball(league, matches, env) {
  const params = new URLSearchParams();
  for (const id of unique(matches.flatMap((m) => m.team_ids))) params.append("team_ids[]", id);
  if (league === "nba") for (const day of unique(matches.map((m) => m.day))) params.append("dates[]", day);
  else for (const season of unique(matches.map((m) => m.season))) params.append("seasons[]", season);
  params.append("per_page", "100");
  const path = league === "nba" ? "/v1/games" : "/nfl/v1/games";
  return {
    url: `https://api.balldontlie.io${path}?${params}`,
    headers: { Authorization: env.BALLDONTLIE_API_KEY },
    read: (body) => body.data.map((row) => [row.id, ballUpdate(row)]),
  };
}

const SOURCES = {
  "football-data": {
    key: "FOOTBALL_DATA_API_KEY",
    request(matches, env) {
      const days = matches.map((m) => m.day).sort();
      const params = new URLSearchParams({
        ids: matches.map((m) => m.upstream_id).join(","),
        dateFrom: nextDay(days[0], -1),
        dateTo: nextDay(days.at(-1), 1),
      });
      return {
        url: `https://api.football-data.org/v4/matches?${params}`,
        headers: { "X-Auth-Token": env.FOOTBALL_DATA_API_KEY },
        read: (body) => body.matches.map((row) => [row.id, footballUpdate(row)]),
      };
    },
  },
  nba: { key: "BALLDONTLIE_API_KEY", request: (matches, env) => ball("nba", matches, env) },
  nfl: { key: "BALLDONTLIE_API_KEY", request: (matches, env) => ball("nfl", matches, env) },
};

// ── which matches are on ──────────────────────────────────────────────────────

const open = (match, update) =>
  match.time_known &&
  ![match.status, update?.status].some((s) => s === "finished" || s === "off");

export function playing(match, now, update) {
  const start = Date.parse(match.kickoff);
  return open(match, update) && now >= start - EARLY && now <= start + WINDOW[match.source];
}

// Past its playing window with no final result yet. The app only asks for this
// when it is opened or brought back: its repeating refresh is for live matches.
export function missed(match, now, update) {
  const start = Date.parse(match.kickoff);
  return open(match, update) && now > start + WINDOW[match.source] && now <= start + CATCH_UP;
}

async function morning(request, env) {
  const res = await env.ASSETS.fetch(new Request(new URL("/data/scores.json", request.url)));
  if (!res.ok) return null;
  return res.json().catch(() => null);
}

export async function scores({ request, env }, now = Date.now()) {
  const built = await morning(request, env);
  // No file: scores are switched off, and nothing is asked of anyone.
  if (!built?.sources) return json({ updates: {} });
  await env.DB.prepare(TABLE).run();
  const { results } = await env.DB.prepare("SELECT key, at, body FROM score_cache").all();
  const cache = new Map(results.map((r) => [r.key, { at: r.at, updates: JSON.parse(r.body || "{}") }]));

  const due = [];
  for (const [name, source] of Object.entries(SOURCES)) {
    const have = cache.get(name)?.updates ?? {};
    const held = built.sources[name]?.data ?? [];
    const on = held.filter((m) => playing(m, now, have[m.id]));
    const late = held.filter((m) => missed(m, now, have[m.id]));
    if ((on.length || late.length) && env[source.key]) {
      // One request covers both, so a live source picks up its late results too.
      due.push({ name, source, wanted: [...on, ...late], live: on.length > 0, at: cache.get(name)?.at ?? 0 });
    }
  }

  if (due.length) {
    // Matches on now go first; then the longest waiting, so two sports take turns.
    due.sort((a, b) => b.live - a.live || a.at - b.at);
    const { name, source, wanted } = due[0];
    const claim = await env.DB.prepare(
      "INSERT INTO score_cache (key, at) VALUES ('slot', ?1) " +
        "ON CONFLICT(key) DO UPDATE SET at = ?1 WHERE score_cache.at <= ?2",
    ).bind(now, now - SLOT_MS).run();
    if (claim.meta.changes === 1) {
      const known = new Set((built.sources[name].data ?? []).map((m) => m.id));
      const updates = Object.fromEntries(
        Object.entries(cache.get(name)?.updates ?? {}).filter(([id]) => known.has(id)),
      );
      try {
        const ask = source.request(wanted, env);
        const res = await fetch(ask.url, { headers: ask.headers, signal: AbortSignal.timeout(10_000) });
        if (!res.ok) throw new Error(`${name} ${res.status}`);
        for (const [upstream, update] of ask.read(await res.json())) {
          const id = `${name}:${upstream}`;
          if (known.has(id)) updates[id] = { ...update, updated_at: z(now) };
        }
      } catch (error) {
        // The last known score stays, with the time it was read.
        console.log(`scores: ${name} failed: ${error.message}`);
      }
      await env.DB.prepare(
        "INSERT INTO score_cache (key, at, body) VALUES (?1, ?2, ?3) " +
          "ON CONFLICT(key) DO UPDATE SET at = ?2, body = ?3",
      ).bind(name, now, JSON.stringify(updates)).run();
      cache.set(name, { at: now, updates });
    }
  }

  const updates = {};
  for (const name of Object.keys(SOURCES)) Object.assign(updates, cache.get(name)?.updates);
  return json({ updates });
}

export const onRequestGet = (context) => scores(context);
