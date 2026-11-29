// The keyboard's late echo (todo qnrg). With Gboard voice typing the last thing said stays "composing"
// in the keyboard while it settles; when Send empties the box, the keyboard commits that phrase again
// a moment later, so it reappears in the empty box after the whole message has gone. A box calls
// `sent(text)` when it empties itself on a send, and asks `isEcho(before, after)` on each input:
// text that lands in the emptied box within a few seconds and is, word for word, the end of what was
// just sent is that echo, and the box drops it. Typing (one letter at a time) can't match a whole
// last word of the message unless it is a one-letter word, and a new dictation rarely repeats the
// end of the message just sent within seconds; the window keeps that risk small.

export const ECHO_MS = 4000;

const words = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim().split(" ").filter(Boolean);

export function echoGuard(now: () => number = Date.now) {
  let last: { words: string[]; at: number } | null = null;
  return {
    /** The box just emptied itself because `text` was sent. */
    sent(text: string) { last = { words: words(text), at: now() }; },
    /** The send did not go through and the words are back in the box: nothing to guard. */
    cancel() { last = null; },
    /** `before` → `after` is the keyboard committing the end of the sent message again. */
    isEcho(before: string, after: string): boolean {
      if (!last || now() - last.at > ECHO_MS || before.trim() !== "") return false;
      const w = words(after);
      if (!w.length || w.length > last.words.length) return false;
      const tail = last.words.slice(last.words.length - w.length);
      if (!w.every((x, i) => x === tail[i])) return false;
      if (w.length === 1 && w[0].length === 1) return false;   // one typed letter that happens to end the message
      last = null;   // one echo per send
      return true;
    },
  };
}
