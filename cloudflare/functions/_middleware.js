// Runs in front of every request, static files included: nothing is served
// without a valid Cloudflare Access token for this application.
//
// Access itself already blocks signed-out visitors. This is the second lock for
// the case where Access is missing or does not cover an address, so it fails
// closed: no settings, no token, or any doubt means 403.
//
// ACCESS_AUD may list several tags, comma separated: Cloudflare's setup can end
// with one app for the pages.dev address and another for preview addresses.

const KEY_CACHE_MS = 60 * 60 * 1000;
let cachedKeys = null; // { team, fetchedAt, keys }

const decode = (part) =>
  Uint8Array.from(atob(part.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const decodeJson = (part) => JSON.parse(new TextDecoder().decode(decode(part)));

async function signingKeys(team, fresh) {
  const now = Date.now();
  if (!fresh && cachedKeys?.team === team && now - cachedKeys.fetchedAt < KEY_CACHE_MS) {
    return cachedKeys.keys;
  }
  const res = await fetch(`https://${team}/cdn-cgi/access/certs`);
  if (!res.ok) throw new Error(`certs ${res.status}`);
  const { keys } = await res.json();
  cachedKeys = { team, fetchedAt: now, keys };
  return keys;
}

export async function verifyToken(token, team, audience, now = Date.now()) {
  const parts = token.split(".");
  if (parts.length !== 3) return false;
  const header = decodeJson(parts[0]);
  const claims = decodeJson(parts[1]);
  if (header.alg !== "RS256") return false;

  // Access rotates its keys; refetch once when the key id is new.
  let jwk = (await signingKeys(team, false)).find((k) => k.kid === header.kid);
  if (!jwk) jwk = (await signingKeys(team, true)).find((k) => k.kid === header.kid);
  if (!jwk) return false;

  const key = await crypto.subtle.importKey(
    "jwk",
    jwk,
    { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
    false,
    ["verify"],
  );
  const signed = new TextEncoder().encode(`${parts[0]}.${parts[1]}`);
  if (!(await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, decode(parts[2]), signed))) {
    return false;
  }

  const seconds = now / 1000;
  const audiences = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
  const accepted = audience.split(",").map((a) => a.trim()).filter(Boolean);
  return (
    claims.iss === `https://${team}` &&
    accepted.some((a) => audiences.includes(a)) &&
    typeof claims.exp === "number" &&
    claims.exp > seconds &&
    (claims.nbf === undefined || claims.nbf <= seconds + 60)
  );
}

export async function onRequest({ request, env, next }) {
  const refuse = () =>
    new Response("Forbidden", { status: 403, headers: { "Cache-Control": "no-store" } });
  const token = request.headers.get("Cf-Access-Jwt-Assertion");
  if (!env.ACCESS_TEAM_DOMAIN || !env.ACCESS_AUD || !token) return refuse();
  try {
    if (!(await verifyToken(token, env.ACCESS_TEAM_DOMAIN, env.ACCESS_AUD))) return refuse();
  } catch {
    return refuse();
  }
  return next();
}
