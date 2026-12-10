// POST /api/taps/ack {ids} - the PC has committed these; delete them.

export async function onRequestPost({ request, env }) {
  if (!request.headers.get("Content-Type")?.startsWith("application/json")) {
    return Response.json({ error: "expected application/json" }, { status: 415 });
  }
  const body = await request.json().catch(() => null);
  const ids = body?.ids;
  if (!Array.isArray(ids) || ids.length > 500 || !ids.every((i) => typeof i === "string")) {
    return Response.json({ error: "invalid ids" }, { status: 400 });
  }
  // One bound parameter per statement stays inside D1's per-query limit.
  const remove = env.DB.prepare("DELETE FROM taps WHERE id = ?");
  if (ids.length) await env.DB.batch(ids.map((id) => remove.bind(id)));
  return Response.json({ deleted: ids.length });
}
