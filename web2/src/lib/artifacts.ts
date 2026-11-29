// How a deliverable or attachment opens in the app (tasks sgax, snz4). Pure, so tests/artifacts.test.ts
// can check it without a browser. ArtifactList (components/Activity.tsx) and ArtifactViewer use it.
import type { Artifact } from "../data/types.ts";

const MD = /\.(md|markdown)$/i;
const TEXT = /\.(txt|log|csv|tsv|json|ya?ml|toml|ini|py|sh|ts|tsx|js|rs|kt|c|h|cpp|sql)$/i;
const MAX_TEXT_BYTES = 2_000_000;

export const isMarkdown = (a: Artifact) => MD.test(a.path ?? "");

/** What the in-app viewer shows for it: rendered text, the picture, the video, or nothing (opens elsewhere). */
export function viewAs(a: Artifact): "text" | "image" | "video" | null {
  if (a.kind !== "file" || a.missing) return null;
  const p = a.path ?? "";
  if ((MD.test(p) || TEXT.test(p)) && (a.size ?? 0) <= MAX_TEXT_BYTES) return "text";
  const m = a.mime ?? "";
  if (m.startsWith("image/")) return "image";
  if (m.startsWith("video/")) return "video";
  return null;
}

/** A phone or tablet browser (or the Android app's WebView): none of them show a PDF in a page. */
export const isMobile = (ua: string) => /Android|iPhone|iPad|iPod|Mobile/i.test(ua);

/** How a tap opens it: "read" in the app's viewer, "tab" (the browser shows it, or downloads it), or
 *  "drive" (its Google Drive page: the Drive app on the phone). A PDF opens on Drive on the phone,
 *  since phone browsers and the Android app can't show one; on a computer it opens in a tab. */
export function openKind(a: Artifact, mobile = false): "read" | "tab" | "drive" {
  if (a.kind === "url" || a.missing) return "tab";
  if (viewAs(a)) return "read";
  const m = a.mime ?? "";
  if (m === "application/pdf") return mobile && a.drive ? "drive" : "tab";
  if (/^(text|audio)\//.test(m)) return "tab";
  return a.drive ? "drive" : "tab";
}

/** The link that saves the file instead of showing it (server: `?download=1`), or null for a link or a gone file. */
export function downloadUrl(a: Artifact): string | null {
  if (a.kind !== "file" || a.missing) return null;
  return `${a.url}${a.url.includes("?") ? "&" : "?"}download=1`;
}
