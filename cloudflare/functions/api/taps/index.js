// GET  /api/taps  - the PC reads the taps it has not saved yet.
// POST /api/taps  - the phone records one tap. The id is made on the phone, so
//                   sending the same tap again changes nothing.

export const ACTIONS = [
  "more", "less", "mute_topic", "mute_source", "wrong_tier", "follow", "unfollow",
  "unmute_topic", "unmute_source", "undo", "save", "unsave", "follow_settings",
  "follow_story", "unfollow_story",
  "show_trader", "hide_trader", "reset_trader",
];
const BATCH = 500;
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const json = (body, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });

// These two carry a few names and sections as JSON.
const MAX_VALUE = { follow_settings: 600, follow_story: 600 };

const optionalText = (v, max) => v == null || (typeof v === "string" && v.length <= max);

export async function onRequestGet({ env }) {
  const { results } = await env.DB.prepare(
    "SELECT id, article_id, action, value, created_at FROM taps ORDER BY created_at LIMIT ?",
  )
    .bind(BATCH)
    .all();
  return json({ taps: results });
}

export async function onRequestPost({ request, env }) {
  // A cross-site form cannot send this content type without a CORS preflight.
  if (!request.headers.get("Content-Type")?.startsWith("application/json")) {
    return json({ error: "expected application/json" }, 415);
  }
  const tap = await request.json().catch(() => null);
  const valid =
    tap &&
    typeof tap.id === "string" && ID.test(tap.id) &&
    ACTIONS.includes(tap.action) &&
    optionalText(tap.article_id, 100) &&
    optionalText(tap.value, MAX_VALUE[tap.action] ?? 200) &&
    typeof tap.created_at === "string" && tap.created_at.length <= 40;
  if (!valid) return json({ error: "invalid tap" }, 400);
  await env.DB.prepare(
    "INSERT OR IGNORE INTO taps (id, article_id, action, value, created_at) VALUES (?, ?, ?, ?, ?)",
  )
    .bind(tap.id, tap.article_id ?? null, tap.action, tap.value ?? null, tap.created_at)
    .run();
  return json({ saved: tap.id });
}
