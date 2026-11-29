// Inline images in Markdown (todo MTD-8jdsqh): only this server's own artifact files.
const FILE = /^\/api\/artifacts\/\d+\/file$/;

/** `attachment:ID` -> the served file URL; anything else null. */
export function attachmentUrl(url: string): string | null {
  const m = /^attachment:(\d+)$/.exec(url.trim());
  return m ? `/api/artifacts/${m[1]}/file` : null;
}

/** May this image src be loaded? Only `/api/artifacts/ID/file` (never a remote or protocol-relative URL). */
export const isOwnImage = (src: unknown): src is string => typeof src === "string" && FILE.test(src);
