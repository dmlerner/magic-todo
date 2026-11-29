/** Re-size an auto-growing textarea without moving the page (todo rkcq).
 *
 *  Every growing box (reply, notes, title, subtask add, capture) measures its text by collapsing itself for a
 *  moment (`height: 0`, then `scrollHeight`). For that instant the page around it is shorter, so a scroller that
 *  was near its bottom gets its scroll pulled up, and setting the real height back does not push it down again:
 *  typing jumped the view up, once the text wrapped past one line. Here the box's parent keeps its height while
 *  `measure` runs, so nothing around the box moves, and the scroll of every scroller above it (and the page) is
 *  put back as it was. `measure` does the collapse and sets the new height; it runs synchronously. */
export function holdScroll(el: HTMLElement, measure: () => void): void {
  const parent = el.parentElement;
  const held = parent ? parent.style.minHeight : "";
  if (parent) parent.style.minHeight = `${parent.offsetHeight}px`;
  const saved: [Element, number][] = [];
  for (let n: Element | null = el.parentElement; n; n = n.parentElement) if (n.scrollTop) saved.push([n, n.scrollTop]);
  const page = document.scrollingElement;
  if (page && page.scrollTop && !saved.some(([n]) => n === page)) saved.push([page, page.scrollTop]);
  try {
    measure();
  } finally {
    if (parent) parent.style.minHeight = held;
    for (const [n, top] of saved) if (n.scrollTop !== top) n.scrollTop = top;
  }
}
