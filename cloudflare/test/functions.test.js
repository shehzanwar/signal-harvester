import assert from "node:assert/strict";
import { before, test } from "node:test";
import { onRequest, verifyToken } from "../functions/_middleware.js";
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
