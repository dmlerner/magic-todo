// The old Claude addresses and where they go now (docs/design-ground-up-ui.md 4.8, 5.3). Pure, for node tests.
export const SEG_PARAM = "seg";
export const PROJECT_PARAM = "project"; // #/claude?project=<folder>: the Claude view narrowed to that project (`project:<folder>`)
/** The old segment links: each is a section of the Claude view. */
const SEG_SECTION: Record<string, string> = { needs: "needs-you", finished: "finished", running: "running", questions: "questions" };

/** Where an old Claude address goes (null: it is current). `seg=chats` is the Chats view; `seg=system` stays a page. */
export function claudeRedirect(params: URLSearchParams): { screen: "claude" | "chat"; params: Record<string, string> } | null {
  const project = params.get(PROJECT_PARAM), seg = params.get(SEG_PARAM);
  const rest = Object.fromEntries(params);
  delete rest[PROJECT_PARAM];
  if (project) return { screen: "claude", params: { ...rest, q: `project:${project}` } };
  if (seg === "chats") { delete rest[SEG_PARAM]; return { screen: "chat", params: rest }; }
  if (seg && SEG_SECTION[seg]) { delete rest[SEG_PARAM]; return { screen: "claude", params: { ...rest, section: SEG_SECTION[seg] } }; }
  return null;
}
