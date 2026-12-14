// The offline edition: one complete morning's data, saved on the phone in one go.
//
// The page downloads every file of a new edition into its own cache and only
// when all of it has arrived says "this one is current" (a small cache called
// "pointer", which the service worker reads). Until then the app keeps reading
// the edition it had, so yesterday's and today's stories are never mixed, and an
// interrupted download or an expired login leaves the saved edition working.
import { useSyncExternalStore } from "react";
import { IS_STATIC_MODE } from "../api/client";
import {
  CORE_FILES,
  EDITION_MAX_BYTES,
  OWNER_FILES,
  detailFiles,
  editionId,
  isNewerEdition,
  newestDays,
  type EditionMeta,
} from "./editionPlan";
import { IS_PRIVATE, markSessionExpired } from "./session";
import { flushTaps } from "./taps";

export type EditionStatus =
  | "idle"
  | "checking"
  | "downloading"
  | "ready" // a newer edition is saved and waits to be shown
  | "current"
  | "offline" // no answer in time
  | "expired" // the login has run out
  | "failed";

export interface Held {
  id: string;
  exportedAt: string;
  savedAt: number;
}

interface State {
  status: EditionStatus;
  /** The edition the app is showing, if one is saved. */
  held: Held | null;
  /** A downloaded edition not yet shown. */
  waiting: { id: string; exportedAt: string } | null;
}

const KEY = "signal-edition";
const POINTER_CACHE = "pointer";
const COMPLETE = "__complete";
/** How long to wait for the answer "is there a newer edition?". */
export const CHECK_MS = 3000;
const FILE_MS = 30_000;
let cleared = false;
const CONCURRENCY = 4;

const scope = () => new URL(import.meta.env.BASE_URL, location.origin).href;
const pointerKey = () => `${scope()}__active`;
const enabled = () => IS_STATIC_MODE && typeof caches !== "undefined";

let state: State = { status: "idle", held: readHeld(), waiting: null };
const listeners = new Set<() => void>();
const activated = new Set<() => void>();

function set(patch: Partial<State>): void {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
}

function readHeld(): Held | null {
  try {
    const held = JSON.parse(localStorage.getItem(KEY) ?? "null") as Held | null;
    return held && typeof held.id === "string" ? held : null;
  } catch {
    return null;
  }
}

export function useEdition(): State {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => state,
  );
}

/** Called each time a different edition becomes the one shown. */
export function onEditionActivated(listener: () => void): () => void {
  activated.add(listener);
  return () => activated.delete(listener);
}

class Missing extends Error {}
class Gone extends Error {
  constructor(readonly kind: "expired" | "offline") {
    super(kind);
  }
}

const dataUrl = (file: string): URL => new URL(`./data/${file}`, document.baseURI);

/**
 * One file from the network, never from the saved edition (?net= tells the
 * service worker so). Returns null for a file that is not there. Anything that
 * is not the real file, such as the login page, is an error, never saved.
 */
async function fromNetwork(file: string, ms: number): Promise<Blob | null> {
  const clean = dataUrl(file);
  const url = new URL(clean);
  url.searchParams.set("net", String(Date.now()));
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), ms);
  try {
    const res = await fetch(url, { redirect: "manual", cache: "no-store", signal: abort.signal });
    if (res.type === "opaqueredirect" || res.status === 401 || res.status === 403) throw new Gone("expired");
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`${res.status} ${file}`);
    const kind = res.headers.get("content-type") ?? "";
    // A host may answer a missing file with the app's own page.
    if (kind.includes("text/html")) throw new Missing(file);
    return await res.blob();
  } catch (error) {
    if (error instanceof Gone || error instanceof Missing) throw error;
    throw new Gone("offline");
  } finally {
    clearTimeout(timer);
  }
}

/** The newest edition's moment, within CHECK_MS. */
async function offered(): Promise<EditionMeta> {
  try {
    const blob = await fromNetwork("meta.json", CHECK_MS);
    if (!blob) throw new Gone("offline");
    const meta = JSON.parse(await blob.text()) as EditionMeta;
    if (typeof meta.exported_at !== "string") throw new Gone("offline");
    return meta;
  } catch (error) {
    // On the public demo an HTML answer is a bad host, not a login.
    if (error instanceof Missing) throw new Gone(IS_PRIVATE ? "expired" : "offline");
    if (error instanceof SyntaxError) throw new Gone("offline");
    throw error;
  }
}

async function download(meta: EditionMeta, id: string): Promise<void> {
  // Leftovers of a broken download and an older waiting edition go; the one on show stays.
  set({ waiting: null });
  await dropEditions(state.held?.id);
  const cache = await caches.open(`edition-${id}`);
  let bytes = 0;
  const keep = async (file: string, optional: boolean, blob?: Blob | null): Promise<Blob | null> => {
    let body = blob;
    try {
      body ??= await fromNetwork(file, FILE_MS);
    } catch (error) {
      // Not there, or the host's own page in its place: fine for a file that may be absent.
      if (error instanceof Missing && optional) return null;
      throw error;
    }
    if (!body) {
      if (optional) return null;
      throw new Error(`Missing ${file}`);
    }
    bytes += body.size;
    if (bytes > EDITION_MAX_BYTES) throw new Error("Edition is too large");
    await cache.put(
      dataUrl(file).href,
      new Response(body, { headers: { "content-type": "application/json" } }),
    );
    return body;
  };
  const many = async (files: string[], optional: boolean) => {
    const queue = [...files];
    await Promise.all(
      Array.from({ length: CONCURRENCY }, async () => {
        for (let file = queue.shift(); file; file = queue.shift()) await keep(file, optional);
      }),
    );
  };

  const week = (await keep("index-7d.json", false)) as Blob;
  const items = (JSON.parse(await week.text()) as { items?: { fetched_at?: string }[] }).items ?? [];
  await many(CORE_FILES.filter((f) => f !== "index-7d.json"), false);
  // A day in the cards without a file of its own is left out rather than failing the lot.
  await many(detailFiles(newestDays(items), meta), true);
  if (IS_PRIVATE) await many(OWNER_FILES, true);
  // Last of all: an edition without this was interrupted and is never used.
  await cache.put(`${scope()}${COMPLETE}`, new Response("ok"));
}

/** Delete saved editions, except those named in `keep`. */
async function dropEditions(...keep: (string | undefined)[]): Promise<void> {
  const kept = new Set(keep.map((id) => `edition-${id}`));
  for (const name of await caches.keys()) {
    if (name.startsWith("edition-") && !kept.has(name)) await caches.delete(name);
  }
}

async function isComplete(id: string): Promise<boolean> {
  if (!(await caches.has(`edition-${id}`))) return false;
  const cache = await caches.open(`edition-${id}`);
  return !!(await cache.match(`${scope()}${COMPLETE}`));
}

async function show(id: string, exportedAt: string): Promise<void> {
  const pointer = await caches.open(POINTER_CACHE);
  await pointer.put(pointerKey(), new Response(id));
  const held: Held = { id, exportedAt, savedAt: Date.now() };
  try {
    localStorage.setItem(KEY, JSON.stringify(held));
  } catch {
    /* storage disabled */
  }
  await dropEditions(id);
  set({ held, waiting: null, status: "current" });
  activated.forEach((l) => l());
}

let running: Promise<void> | null = null;

/**
 * Look for a newer edition and save it. The first edition on a phone, and one
 * the person asked for (`show`), is shown as soon as it is saved; any other is
 * offered as "New edition ready".
 */
export function checkEdition(options: { show?: boolean } = {}): Promise<void> {
  if (!enabled() || cleared) return Promise.resolve();
  running ??= run(options).finally(() => {
    running = null;
  });
  return running;
}

async function run({ show: showNow }: { show?: boolean }): Promise<void> {
  const nav = navigator as Navigator & { connection?: { saveData?: boolean } };
  try {
    if (state.waiting && showNow) return await show(state.waiting.id, state.waiting.exportedAt);
    set({ status: "checking" });
    const meta = await offered();
    const held = state.held;
    if (!isNewerEdition(held?.exportedAt, meta.exported_at)) {
      return set({ status: state.waiting ? "ready" : "current" });
    }
    const id = editionId(meta.exported_at);
    if (state.waiting?.id === id) return set({ status: "ready" });
    // Data saver on: the phone is not asked to download unless the person asks.
    if (held && nav.connection?.saveData && !showNow) return set({ status: "current" });
    set({ status: "downloading" });
    await download(meta, id);
    if (!held || showNow) return await show(id, meta.exported_at);
    set({ status: "ready", waiting: { id, exportedAt: meta.exported_at } });
  } catch (error) {
    // A download that broke off leaves the saved edition as it was, and no half of a new one.
    await dropEditions(state.held?.id, state.waiting?.id).catch(() => undefined);
    if (error instanceof Gone) {
      if (error.kind === "expired") markSessionExpired();
      set({ status: error.kind });
    } else {
      set({ status: "failed" });
    }
  }
}

/** "New edition ready": show the one that is saved. */
export function showWaiting(): Promise<void> {
  return checkEdition({ show: true });
}

/** On start: forget an edition the phone no longer holds in full. */
export async function startEdition(): Promise<void> {
  if (!enabled()) return;
  if (state.held && !(await isComplete(state.held.id).catch(() => false))) {
    try {
      localStorage.removeItem(KEY);
    } catch {
      /* storage disabled */
    }
    set({ held: null });
  }
  await checkEdition();
}

/**
 * "Clear this phone": sends the taps still waiting, then removes everything the
 * app saved: editions, app files, settings, saved lists and the service worker.
 */
export async function clearPhone(): Promise<void> {
  if (IS_PRIVATE) {
    await Promise.race([flushTaps().catch(() => undefined), new Promise((r) => setTimeout(r, CHECK_MS))]);
  }
  cleared = true;
  try {
    localStorage.clear();
    sessionStorage.clear();
  } catch {
    /* storage disabled */
  }
  if (typeof caches !== "undefined") {
    for (const name of await caches.keys()) await caches.delete(name);
  }
  if ("serviceWorker" in navigator) {
    for (const reg of await navigator.serviceWorker.getRegistrations()) await reg.unregister();
  }
  set({ held: null, waiting: null, status: "idle" });
}

/** Can this phone open the app with no signal? A plain answer for the More screen. */
export async function offlineReport(): Promise<{ ready: boolean; text: string }> {
  if (!enabled() || !("serviceWorker" in navigator)) {
    return { ready: false, text: "Not available in this browser." };
  }
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    if (!reg?.active) return { ready: false, text: "Not ready: the app has not been saved on this phone yet." };
    if (!navigator.serviceWorker.controller) {
      return { ready: false, text: "Not ready: close the app and open it again once while online." };
    }
    const keys = await caches.keys();
    if (!keys.some((k) => k.startsWith("app-"))) return { ready: false, text: "Not ready: the app files are missing." };
    if (!state.held || !keys.includes(`edition-${state.held.id}`)) {
      return { ready: false, text: "Not ready: no edition saved yet. Stay online a minute." };
    }
    return { ready: true, text: "Ready: the app and the saved edition open without signal." };
  } catch {
    return { ready: false, text: "Not ready: this phone would not let the app save files." };
  }
}
