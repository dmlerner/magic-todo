// Reading a deliverable in the app (tasks sgax, snz4): a Markdown or text file a Claude run reported
// opens in a sheet, rendered, instead of as raw text in a browser tab; a picture or video shows in
// the same sheet. Everything else opens elsewhere (lib/artifacts.ts openKind): PDFs and pages in a
// new tab (on the phone a PDF opens on Drive), other files (Word, Excel ...) on their Google Drive
// page, which on the phone is the Drive app. Every file can also be downloaded. See ArtifactList (Activity.tsx).
// The sheet is the one Markdown viewer's DocSheet (MarkdownViewer.tsx, MTD-aztc61): outline, Raw, doc links.
import { Download, ExternalLink } from "lucide-react";
import { useEffect, useState } from "react";
import type { Artifact } from "@/data/types";
import { downloadUrl, isMarkdown, viewAs } from "@/lib/artifacts";
import { DocSheet, useProjectBase } from "./MarkdownViewer";

export { openKind } from "@/lib/artifacts";

/** Google Drive's triangle, in the current colour (lucide has no brand icons). */
export function DriveIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinejoin="round" className={className} aria-hidden="true">
      <path d="M8.5 3.5h7l6 10.5-3.5 6h-12L2.5 14z" /><path d="M8.5 3.5 15 14.5h6.5M15.5 3.5 9 14.5l-3 5.5M2.5 14H15" />
    </svg>
  );
}

const iconBtn = "grid size-10 place-items-center rounded-md text-fg-3 hover:bg-white/[0.06] hover:text-fg";

export function ArtifactViewer({ artifact, onClose }: { artifact: Artifact | null; onClose: () => void }) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const a = artifact;
  const as = a ? viewAs(a) : null;
  const base = useProjectBase(a?.path); // a doc of a project: its links to other docs open them
  useEffect(() => {
    if (!a || as !== "text") return;
    let live = true;
    setText(null);
    setError(null);
    fetch(a.url, { credentials: "same-origin", cache: "no-store" })
      .then(async (r) => { if (!r.ok) throw new Error(r.status === 404 ? "The file is gone or can't be served." : `HTTP ${r.status}`); return r.text(); })
      .then((t) => live && setText(t))
      .catch((e: unknown) => live && setError(e instanceof Error && e.message !== "Failed to fetch" ? e.message : "Can't reach the server to read it."));
    return () => { live = false; };
  }, [a?.id, a?.url, as]); // eslint-disable-line react-hooks/exhaustive-deps
  const md = !!a && isMarkdown(a);
  const dl = a ? downloadUrl(a) : null;
  const actions = a && <>
    {dl && <a href={dl} download aria-label="Download" title="Download" data-testid="viewer-download" className={iconBtn}><Download className="size-[18px]" /></a>}
    {a.drive && <a href={a.drive} target="_blank" rel="noopener" aria-label="Open in Google Drive" title="Open in Google Drive" className={iconBtn}><DriveIcon className="size-[18px]" /></a>}
    {as === "text" && <a href={a.url} target="_blank" rel="noopener" aria-label="Open the raw file" title="Open the raw file" className={iconBtn}><ExternalLink className="size-[18px]" /></a>}
  </>;
  // pictures and videos fill the sheet; text is the one viewer's body (MarkdownViewer.tsx: outline, Raw)
  const media = as === "image" ? <img src={a!.url} alt={a!.label} className="mx-auto max-h-full max-w-full rounded-md object-contain" data-testid="viewer-image" />
    : as === "video" ? <video src={a!.url} controls playsInline preload="metadata" className="mx-auto max-h-full max-w-full rounded-md" />
    : undefined;
  return (
    <DocSheet open={!!a} onClose={onClose} title={a?.label ?? ""} sub={a?.path} text={as === "text" ? text : null} error={error}
      markdown={md} base={base} actions={actions} testid="artifact-viewer">{media}</DocSheet>
  );
}
