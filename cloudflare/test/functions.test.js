import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { before, test } from "node:test";
import { onRequest, verifyToken } from "../functions/_middleware.js";
import { ballUpdate, footballUpdate, scores } from "../functions/api/scores.js";
import { onRequestPost as ack } from "../functions/api/taps/ack.js";
import { onRequestGet as list, onRequestPost as record } from "../functions/api/taps/index.js";

const TEAM = "team.example.com";
const AUD = "aud-123";
const NOW = Date.now();

let keys;
let jwk;

const b64 = (data) => Buffer.from(data).toString("base64url");

async function sign(claims, kid = "k1", signingKey = keys.privateKey) {
  const head = b64(JSON.stringify({ alg: "RS256", kid }));
  const body = b64(JSON.stringify(claims));
  const signature = await crypto.subtle.sign(
    "RSASSA-PKCS1-v1_5",
    signingKey,
    new TextEncoder().encode(`${head}.${body}`),
  );
  return `${head}.${body}.${b64(new Uint8Array(signature))}`;
}

const good = () => ({ iss: `https://${TEAM}`, aud: [AUD], exp: NOW / 1000 + 600 });

const rsa = () =>
  crypto.subtle.generateKey(
    {
      name: "RSASSA-PKCS1-v1_5",
      modulusLength: 2048,
      publicExponent: new Uint8Array([1, 0, 1]),
      hash: "SHA-256",
    },
    true,
    ["sign", "verify"],
  );

before(async () => {
  keys = await rsa();
  jwk = { ...(await crypto.subtle.exportKey("jwk", keys.publicKey)), kid: "k1" };
  globalThis.fetch = async (url) => {
    assert.equal(url, `https://${TEAM}/cdn-cgi/access/certs`);
    return Response.json({ keys: [jwk] });
  };
});

test("a good token is accepted", async () => {
  assert.equal(await verifyToken(await sign(good()), TEAM, AUD), true);
  assert.equal(await verifyToken(await sign(good()), TEAM, `other-app, ${AUD}`), true);
  assert.equal(await verifyToken(await sign(good()), TEAM, "other-app,"), false);
});

test("wrong audience, issuer, expiry or signature is refused", async () => {
  const other = await rsa();
  const tokens = [
    await sign({ ...good(), aud: ["someone-elses-app"] }),
    await sign({ ...good(), iss: "https://evil.example.com" }),
    await sign({ ...good(), exp: NOW / 1000 - 1 }),
    await sign(good(), "k1", other.privateKey),
    await sign(good(), "unknown-key"),
    "not-a-token",
  ];
  for (const token of tokens) {
    assert.equal(await verifyToken(token, TEAM, AUD), false);
  }
});

test("middleware fails closed", async () => {
  const run = (headers, env) =>
    onRequest({
      request: new Request("https://x.pages.dev/data/meta.json", { headers }),
      env,
      next: () => new Response("secret"),
    });
  const env = { ACCESS_TEAM_DOMAIN: TEAM, ACCESS_AUD: AUD };
  const token = { "Cf-Access-Jwt-Assertion": await sign(good()) };

  assert.equal((await run({}, env)).status, 403);
  assert.equal((await run(token, {})).status, 403);
  assert.equal((await run({ "Cf-Access-Jwt-Assertion": "a.b.c" }, env)).status, 403);
  assert.equal(await (await run(token, env)).text(), "secret");
});

// A stand-in for D1 that behaves like the three statements used.
function fakeDb() {
  const rows = new Map();
  const statement = (sql, args = []) => ({
    bind: (...values) => statement(sql, values),
    all: async () => ({ results: [...rows.values()].slice(0, args[0]) }),
    run: async () => {
      if (sql.startsWith("INSERT OR IGNORE")) {
        const [id, article_id, action, value, created_at] = args;
        if (!rows.has(id)) rows.set(id, { id, article_id, action, value, created_at });
      } else if (sql.startsWith("DELETE")) {
        rows.delete(args[0]);
      }
    },
  });
  return {
    rows,
    prepare: (sql) => statement(sql),
    batch: async (statements) => Promise.all(statements.map((s) => s.run())),
  };
}

const post = (body, type = "application/json") =>
  new Request("https://x.pages.dev/api/taps", {
    method: "POST",
    headers: { "Content-Type": type },
    body: JSON.stringify(body),
  });

const TAP = {
  id: "6f1c2a9e-0b3d-4c5e-9a1f-2d3e4f5a6b7c",
  article_id: "abc",
  action: "wrong_tier",
  value: "T1",
  created_at: "2026-12-10T12:00:00Z",
};

test("a tap sent twice is stored once, and deleted only on ack", async () => {
  const env = { DB: fakeDb() };
  await record({ request: post(TAP), env });
  await record({ request: post(TAP), env });
  assert.equal(env.DB.rows.size, 1);
  assert.deepEqual((await (await list({ env })).json()).taps, [TAP]);
  assert.equal(env.DB.rows.size, 1, "listing must not delete");

  await ack({ request: post({ ids: [TAP.id] }), env });
  assert.equal(env.DB.rows.size, 0);
});

test("bad taps are refused", async () => {
  const env = { DB: fakeDb() };
  for (const body of [
    { ...TAP, id: "1" },
    { ...TAP, action: "drop_table" },
    { ...TAP, value: "x".repeat(201) },
    null,
  ]) {
    assert.equal((await record({ request: post(body), env })).status, 400);
  }
  assert.equal((await record({ request: post(TAP, "text/plain"), env })).status, 415);
  assert.equal((await ack({ request: post({ ids: "all" }), env })).status, 400);
  assert.equal(env.DB.rows.size, 0);
});

test("the A4 taps are accepted, and only settings may be long", async () => {
  const env = { DB: fakeDb() };
  const long = JSON.stringify({ name: "x".repeat(40), also: ["y".repeat(40), "z".repeat(40)], only: ["sports", "world"] });
  assert.ok(long.length > 150 && long.length <= 600);
  const taps = [
    { ...TAP, action: "undo", value: TAP.id },
    { ...TAP, action: "save", value: null },
    { ...TAP, action: "unsave", value: null },
    { ...TAP, action: "follow_settings", value: long + " ".repeat(300) },
  ];
  for (const [i, tap] of taps.entries()) {
    const id = TAP.id.slice(0, -1) + i;
    assert.equal((await record({ request: post({ ...tap, id }), env })).status, 200, tap.action);
  }
  const tooLong = { ...TAP, action: "follow_settings", value: "x".repeat(601) };
  assert.equal((await record({ request: post(tooLong), env })).status, 400);
});

test("the story taps are accepted", async () => {
  const env = { DB: fakeDb() };
  const value = JSON.stringify({ name: "x".repeat(60), needs: ["y".repeat(80)], also: ["z".repeat(80)], only: ["sports"] });
  assert.ok(value.length > 200 && value.length <= 600);
  assert.equal((await record({ request: post({ ...TAP, action: "follow_story", value }), env })).status, 200);
  const stop = { ...TAP, id: TAP.id.slice(0, -1) + 9, action: "unfollow_story", value: "vantor" };
  assert.equal((await record({ request: post(stop), env })).status, 200);
});

// ── scores ───────────────────────────────────────────────────────────────────

const cases = JSON.parse(
  readFileSync(new URL("../../tests/fixtures/scores/live_cases.json", import.meta.url), "utf8"),
);
const at = (iso) => Date.parse(iso);

// Made-up matches: two sports playing at once on an evening in January.
const match = (source, upstream_id, kickoff, extra = {}) => ({
  id: `${source}:${upstream_id}`, source, upstream_id, kickoff, time_known: true,
  status: "scheduled", day: kickoff.slice(0, 10), season: 2026, team_ids: [7], ...extra,
});
const BUILT = {
  sources: {
    "football-data": { data: [match("football-data", 11, "2027-01-09T20:00:00Z")] },
    nba: { data: [match("nba", 22, "2027-01-09T20:00:00Z")] },
    nfl: { data: [] },
  },
};

// A stand-in for D1: the statements the scores function uses.
function scoreDb() {
  const rows = new Map();
  const statement = (sql, args = []) => ({
    bind: (...values) => statement(sql, values),
    all: async () => ({ results: [...rows.values()].map((r) => ({ ...r })) }),
    run: async () => {
      if (sql.startsWith("CREATE")) return { meta: { changes: 0 } };
      if (sql.includes("'slot'")) {
        const [now, before] = args;
        if (rows.has("slot") && rows.get("slot").at > before) return { meta: { changes: 0 } };
        rows.set("slot", { key: "slot", at: now, body: null });
      } else {
        const [key, when, body] = args;
        rows.set(key, { key, at: when, body });
      }
      return { meta: { changes: 1 } };
    },
  });
  return { rows, prepare: (sql) => statement(sql) };
}

function world(built = BUILT, answer) {
  const asked = [];
  globalThis.fetch = async (url, options) => {
    asked.push({ url: String(url), headers: options.headers });
    if (answer) return answer(String(url));
    return String(url).includes("football-data")
      ? Response.json({ matches: [{ id: 11, status: "IN_PLAY", score: { fullTime: { home: 1, away: 0 } } }] })
      : Response.json({ data: [{ id: 22, status: "2nd Qtr", status_state: "in_progress", home_team_score: 50, visitor_team_score: 48 }] });
  };
  const env = {
    DB: scoreDb(),
    FOOTBALL_DATA_API_KEY: "fd-secret",
    BALLDONTLIE_API_KEY: "bdl-secret",
    ASSETS: { fetch: async () => (built ? Response.json(built) : new Response("no", { status: 404 })) },
  };
  const ask = async (now) => {
    const res = await scores({ request: new Request("https://x.pages.dev/api/scores"), env }, at(now));
    const text = await res.text();
    assert.ok(!text.includes("secret"), "a key reached the app");
    return JSON.parse(text).updates;
  };
  return { asked, env, ask };
}

test("both languages of the source rules agree", () => {
  for (const { row, want } of cases.football) assert.deepEqual(footballUpdate(row), want);
  for (const { row, want } of cases.ball) assert.deepEqual(ballUpdate(row), want);
});

test("at most one upstream request every 5 minutes, however many ask", async () => {
  const { asked, ask } = world();
  await Promise.all([ask("2027-01-09T20:10:00Z"), ask("2027-01-09T20:10:00Z")]);
  await ask("2027-01-09T20:14:59Z");
  assert.equal(asked.length, 1);
  await ask("2027-01-09T20:15:00Z");
  assert.equal(asked.length, 2);
  // The two sports take turns, and both scores are kept.
  assert.ok(asked[0].url.includes("football-data") !== asked[1].url.includes("football-data"));
  const updates = await ask("2027-01-09T20:16:00Z");
  assert.equal(asked.length, 2);
  assert.equal(updates["football-data:11"].home_score, 1);
  assert.equal(updates["nba:22"].detail, "2nd Qtr");
});

test("nobody playing, nothing asked", async () => {
  const { asked, ask } = world();
  await ask("2027-01-09T19:00:00Z");
  await ask("2027-01-10T20:00:01Z"); // past even the catch-up day
  assert.equal(asked.length, 0);
});

test("a finished match stops the requests and keeps its result", async () => {
  const built = { sources: { "football-data": BUILT.sources["football-data"] } };
  const { asked, ask } = world(built, () =>
    Response.json({ matches: [{ id: 11, status: "FINISHED", score: { fullTime: { home: 2, away: 2 } } }] }));
  await ask("2027-01-09T22:00:00Z");
  const updates = await ask("2027-01-09T22:30:00Z");
  assert.equal(asked.length, 1);
  assert.equal(updates["football-data:11"].status, "finished");
});

test("each source failing keeps the last known score and its time", async () => {
  for (const name of ["football-data", "nba", "nfl"]) {
    const built = { sources: { [name]: { data: [match(name, 11, "2027-01-09T20:00:00Z")] } } };
    let broken = false;
    const row = name === "football-data"
      ? { matches: [{ id: 11, status: "IN_PLAY", score: { fullTime: { home: 3, away: 0 } } }] }
      : { data: [{ id: 11, status: "1st Qtr", status_state: "in_progress", home_team_score: 3, visitor_team_score: 0 }] };
    const { asked, ask } = world(built, () => {
      if (broken) throw new Error("network down");
      return Response.json(row);
    });
    await ask("2027-01-09T20:10:00Z");
    broken = true;
    const updates = await ask("2027-01-09T20:20:00Z");
    assert.equal(asked.length, 2, name);
    assert.equal(updates[`${name}:11`].home_score, 3, name);
    assert.equal(updates[`${name}:11`].updated_at, "2027-01-09T20:10:00Z", name);
  }
  const { ask } = world(BUILT, () => new Response("slow down", { status: 429 }));
  assert.deepEqual(await ask("2027-01-09T20:10:00Z"), {});
});

test("kick-off is an instant, so a clock change does not move the window", async () => {
  // 1 November 2026: US clocks go back at 09:00Z. A 10:00 PT kick-off is 18:00Z.
  const built = { sources: { nfl: { data: [match("nfl", 33, "2026-11-01T18:00:00Z")] } } };
  const { asked, ask } = world(built);
  await ask("2026-11-01T09:00:00-08:00"); // 17:00Z, still an hour early
  assert.equal(asked.length, 0);
  await ask("2026-11-01T10:00:00-08:00");
  assert.equal(asked.length, 1);
});

test("switched off, or without keys, no source is asked", async () => {
  const off = world(null);
  assert.deepEqual(await off.ask("2027-01-09T20:10:00Z"), {});
  const keyless = world();
  delete keyless.env.FOOTBALL_DATA_API_KEY;
  delete keyless.env.BALLDONTLIE_API_KEY;
  await keyless.ask("2027-01-09T20:10:00Z");
  assert.equal(off.asked.length + keyless.asked.length, 0);
});

test("the keys go only in the request headers", async () => {
  const { asked, ask } = world();
  await ask("2027-01-09T20:10:00Z");
  await ask("2027-01-09T20:15:00Z");
  for (const { url } of asked) assert.ok(!url.includes("secret"));
  assert.deepEqual(asked.map((a) => Object.values(a.headers)[0]).sort(), ["bdl-secret", "fd-secret"]);
});

const footballOnly = (...matches) => ({ sources: { "football-data": { data: matches } } });
const result = (status) => () =>
  Response.json({ matches: [{ id: 11, status, score: { fullTime: { home: 2, away: 1 } } }] });

test("a missed match gets its result when the app is opened", async () => {
  const { asked, ask } = world(footballOnly(match("football-data", 11, "2027-01-09T20:00:00Z")), result("FINISHED"));
  const updates = await ask("2027-01-10T08:00:00Z");
  assert.equal(updates["football-data:11"].status, "finished");
  assert.equal(updates["football-data:11"].home_score, 2);
  await ask("2027-01-10T09:00:00Z");
  assert.equal(asked.length, 1, "asked again after the final result");
});

test("no catch-up once finished or off, or past 24 hours", async () => {
  for (const status of ["finished", "off"]) {
    const { asked, ask } = world(footballOnly(match("football-data", 11, "2027-01-09T20:00:00Z", { status })));
    await ask("2027-01-10T08:00:00Z");
    assert.equal(asked.length, 0, status);
  }
  const off = world(footballOnly(match("football-data", 11, "2027-01-09T20:00:00Z")), result("POSTPONED"));
  await off.ask("2027-01-10T08:00:00Z");
  await off.ask("2027-01-10T09:00:00Z");
  assert.equal(off.asked.length, 1);
  const late = world(footballOnly(match("football-data", 11, "2027-01-09T20:00:00Z")));
  await late.ask("2027-01-10T20:00:01Z");
  assert.equal(late.asked.length, 0);
});

test("a live match goes before a catch-up, within the same 5-minute limit", async () => {
  const built = {
    sources: {
      "football-data": { data: [match("football-data", 11, "2027-01-09T12:00:00Z")] }, // missed
      nba: { data: [match("nba", 22, "2027-01-09T20:00:00Z")] }, // on now
    },
  };
  const { asked, ask } = world(built);
  await Promise.all([ask("2027-01-09T20:10:00Z"), ask("2027-01-09T20:10:00Z")]);
  await ask("2027-01-09T20:14:59Z");
  assert.equal(asked.length, 1);
  await ask("2027-01-09T20:15:00Z");
  assert.equal(asked.length, 2);
  assert.ok(asked.every((a) => a.url.includes("/v1/games")), "the catch-up jumped the live match");
});
