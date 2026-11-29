// The page address (the hash), read and written without React, so node tests and non-component code can use it.

/** The address's params, from a hash like "#/tasks?sort=-created" (empty with no hash: node). */
export function hashParams(hash: string | undefined = globalThis.location?.hash): URLSearchParams {
  return new URLSearchParams((hash ?? "").split("?")[1] ?? "");
}

/** Set (or, with null, remove) one param of the current address without a history entry. */
export function writeParam(key: string, value: string | null): void {
  const loc = globalThis.location;
  if (!loc) return;
  const [path, q = ""] = loc.hash.split("?");
  const params = new URLSearchParams(q);
  if (value) params.set(key, value); else params.delete(key);
  const s = params.toString();
  const next = s ? `${path}?${s}` : path;
  if (loc.hash !== next) loc.replace(next || "#/");
}
