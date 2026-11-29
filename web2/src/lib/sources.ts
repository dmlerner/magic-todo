// Where a change came from (the event's `source`), as History says it. magictodo/history.py MINE is the set that
// counts as Alex's own hands (`by:me`); the rest is `by:claude`.
export const SOURCE: Record<string, string> = {
  web: "App", android: "App", watch: "Watch", keep: "Keep", ha: "Voice", cli: "Terminal",
  claude: "Claude", nl: "Phrase", housekeeper: "Housekeeper", test: "Test",
};
export const MINE = ["web", "android", "watch", "keep", "ha", "cli"];
