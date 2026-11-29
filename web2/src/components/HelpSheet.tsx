import { Hand, Keyboard } from "lucide-react";
import { Fragment } from "react";
import { GESTURES, KEYMAP, goToItems, type KeyDef } from "@/keymap";
import { useStore } from "@/data/store";
import { chordMap } from "@/lib/pins";
import { useUI } from "@/ui-state";
import { Dialog, DialogContent, SheetContent } from "./ui/sheet";

export function Keys({ k }: { k: KeyDef["keys"] }) {
  return (
    <span className="flex shrink-0 flex-wrap items-center justify-end gap-1">
      {k.map((seq, i) => (
        <Fragment key={i}>
          {i > 0 && <span className="px-0.5 text-[11px] text-fg-4">or</span>}
          {seq.map((cap, j) => (
            <kbd key={j} className="inline-flex h-[22px] min-w-[22px] items-center justify-center rounded-[6px] border border-line-strong bg-well px-1.5 font-mono text-[11.5px] font-medium text-fg-2 shadow-[inset_0_-1px_0_rgba(255,255,255,0.04)]">{cap}</kbd>
          ))}
        </Fragment>
      ))}
    </span>
  );
}

/** "?": every shortcut, grouped (and the touch gestures on touch screens). */
export function HelpSheet() {
  const ui = useUI();
  const { pins } = useStore();
  const touch = typeof matchMedia !== "undefined" && matchMedia("(pointer: coarse)").matches;
  const phone = ui.layout === "phone";
  const gestures = (
    <section>
      <h3 className="mb-2 flex items-center gap-2 text-[12px] font-semibold text-fg-3"><Hand className="size-3.5" />Touch</h3>
      <div className="grid gap-1.5">
        {GESTURES.map((g) => (
          <div key={g.gesture} className="flex items-baseline gap-4 text-[14px]">
            <span className="w-[112px] shrink-0 text-fg">{g.gesture}</span><span className="min-w-0 text-fg-3">{g.label}</span>
          </div>
        ))}
      </div>
    </section>
  );
  const keys = (
    <div className="columns-1 gap-8 md:columns-2 [&>section]:mb-5 [&>section]:break-inside-avoid">
      {KEYMAP.map((g) => g.group === "Go to" ? { ...g, items: [...goToItems(pins.slice(0, 9), chordMap(pins)), ...g.items] } : g).map((g) => (
        <section key={g.group}>
          <h3 className="mb-2 text-[12px] font-semibold text-fg-3">{g.group}</h3>
          <div className="grid gap-1.5">
            {g.items.map((it) => (
              <div key={it.label} className="flex min-h-[26px] items-center justify-between gap-4 text-[13.5px]">
                <span className="min-w-0 text-fg-2">{it.label}</span><Keys k={it.keys} />
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
  const body = (
    <div className="overflow-y-auto px-5 pb-5 pt-4 sm:px-6" data-testid="help-sheet">
      <div className="mb-4 flex items-center gap-2.5">
        <span className="grid size-8 place-items-center rounded-lg border border-line bg-raised">{phone ? <Hand className="size-4 text-fg-2" /> : <Keyboard className="size-4 text-fg-2" />}</span>
        <div>
          <div className="text-[16px] font-semibold text-fg">{phone ? "Gestures" : "Shortcuts"}</div>
          <div className="text-[12.5px] text-fg-3">{phone ? "What a tap or a swipe on a task does" : "Keys act on the selected tasks, or the one under the cursor"}</div>
        </div>
      </div>
      {touch && <div className={phone ? "pb-2" : "mb-5"}>{gestures}</div>}
      {!phone && keys}
    </div>
  );
  return (
    <Dialog open={ui.help} onOpenChange={ui.setHelp}>
      {phone ? (
        <SheetContent side="bottom" title="Shortcuts">
          <div className="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-line-strong" />
          {body}
        </SheetContent>
      ) : (
        <DialogContent title="Shortcuts" className="top-[8vh] flex max-h-[84vh] w-[min(860px,calc(100vw-32px))] flex-col">{body}</DialogContent>
      )}
    </Dialog>
  );
}
