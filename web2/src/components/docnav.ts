// Where the Markdown on screen lives (MTD-aztc61): a provider says which project (and file) a text belongs
// to, so Markdown.tsx can turn its relative .md links and `docs/x.md` code into links that open the doc in
// the app's viewer (MarkdownViewer.tsx DocRoute, ?doc=<key>:<path> on any screen).
import { createContext, useContext } from "react";
import { DOC_PARAM, docValue, type DocBase, type DocRef } from "@/lib/docs";
import { href, parseHash } from "@/lib/router";

export const DocBaseContext = createContext<DocBase | null>(null);
export const useDocBase = () => useContext(DocBaseContext);

/** The address that opens `d` over the current screen. */
export function docHref(d: DocRef): string {
  const r = parseHash(location.hash);
  return href(r.screen, r.task, { ...Object.fromEntries(r.params), [DOC_PARAM]: docValue(d) });
}

/** Open a project doc in the viewer (a new history entry, so Back returns to what was open before). */
export function openDoc(d: DocRef) {
  location.hash = docHref(d);
}
