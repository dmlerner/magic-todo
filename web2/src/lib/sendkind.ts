// Which send button the Add box's Enter uses: the one used last on this device (CaptureBar's ring).
// The launcher shortcuts set it (launch.ts) and d/todo/<text> follows it (PathAdd, todo fe5d).
// Pure apart from localStorage, so tests/sendkind.test.ts can run it under node.

export type Kind = "add" | "claude";
export const LAST_KEY = "magictodo.capture.last";

const stored = (): string | null => { try { return localStorage.getItem(LAST_KEY); } catch { return null; } };

/** The button Enter sends with in the Add box. Nothing stored yet: plain Add. */
export const readLast = (): Kind => (stored() === "claude" ? "claude" : "add");

export const writeLast = (k: Kind) => { try { localStorage.setItem(LAST_KEY, k); } catch { /* no storage: fine */ } };

/** What d/todo/<text> does (todo fe5d, Alex: "give the task to claude by default, ie do whatever pressing
 *  enter in the normal add task box would do"): the button Enter would use, and Claude on a device where
 *  neither button has been used yet. */
export const pathKind = (): Kind => (stored() === "add" ? "add" : "claude");
