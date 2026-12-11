export const OTD_CACHE_PREFIX = "signal-wiki-otd-";

/** Remove every cached "on this day" entry except `keep`. */
export function pruneOtdCache(storage: Pick<Storage, "length" | "key" | "removeItem">, keep: string): void {
  const old: string[] = [];
  for (let i = 0; i < storage.length; i++) {
    const key = storage.key(i);
    if (key && key.startsWith(OTD_CACHE_PREFIX) && key !== keep) old.push(key);
  }
  old.forEach((key) => storage.removeItem(key));
}
