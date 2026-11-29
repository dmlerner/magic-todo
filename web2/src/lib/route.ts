/** The route template for metrics, like the server's: ids after tasks/chats/events/jobs/artifacts, and a
 *  Pebble project + ticket, become `{id}`; route words (`/api/summary`, `/tasks/{id}/activity`) stay. */
export function routeOf(path: string): string {
  const segs = path.split("?")[0].split("/");
  return segs.map((s, i) => {
    const prev = segs[i - 1], prev2 = segs[i - 2];
    if (/^(tasks|chats|events|jobs|artifacts|views|offline-events)$/.test(prev ?? "")) return "{id}";
    if (prev === "pebble" && !/^(refresh|settings)$/.test(s)) return "{id}";
    if (prev2 === "pebble" && !/^(refresh|settings)$/.test(prev)) return "{id}";
    return s;
  }).join("/");
}
