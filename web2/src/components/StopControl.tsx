import { Square } from "lucide-react";
import { useState } from "react";
import { useStore } from "@/data/store";
import type { Run } from "@/data/types";
import { Button } from "@/components/ui/button";

/** Stop, with a confirm in place: a mis-tap on a phone must not kill a long run. */
export function StopControl({ task, run }: { task: string; run: Run }) {
  const { stop, online } = useStore();
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  if (!online || run.status !== "running") return null;
  const replying = run.reply?.status === "running";
  if (!confirm) {
    return (
      <Button variant="ghost" size="sm" className="ml-auto -my-1 gap-1.5 text-fg-2 hover:text-late" onClick={() => setConfirm(true)} data-testid="stop" data-write>
        <Square className="!size-3 fill-current" />Stop
      </Button>
    );
  }
  return (
    <div className="basis-full rounded-xl border border-line bg-well p-3.5 animate-fade-up" data-testid="stop-confirm" role="alertdialog" aria-label="Stop this run?">
      <div className="text-[14.5px] font-medium text-fg">{replying ? "Stop sending your reply?" : "Stop Claude now?"}</div>
      <p className="mt-1 text-[13.5px] leading-[20px] text-fg-2">
        {replying ? "The task goes back to how it was before your reply." : "What it has done so far stays, and so does the conversation: reply to pick it up again. It isn't retried, and the task comes back to you."}
      </p>
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={() => setConfirm(false)} disabled={busy} autoFocus>Keep going</Button>
        <Button variant="secondary" size="sm" className="bg-late/15 text-late hover:bg-late/25" disabled={busy} data-testid="stop-confirm-button"
          onClick={async () => { setBusy(true); try { await stop(task); } finally { setBusy(false); setConfirm(false); } }}>
          <Square className="!size-3 fill-current" />{busy ? "Stopping…" : "Stop"}
        </Button>
      </div>
    </div>
  );
}
