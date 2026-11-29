// Files on a chat message (todo ge9a, docs/chat.md "Files"): the same Photo / Record / File buttons,
// drag and drop and upload route as a task's Attachments (Attachments.tsx), plus paste. As in the
// Claude app, the files wait as chips above the box and go with the next message: on Send they are
// uploaded to the chat (POST /api/tasks/ID/attachments), then their ids travel with the message
// (the reply's `files`, or POST /api/chats/ID/start for a new chat, which was made held).
import { Camera, FileText, Mic, Paperclip, Square, X } from "lucide-react";
import { useEffect, useRef, useState, type ComponentProps, type DragEvent } from "react";
import { useStore } from "@/data/store";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { pad, upload, useRecorder } from "./Attachments";
import { ReplyBox } from "./ReplyBox";

export type Staged = { key: number; name: string; blob: Blob; preview?: string; sent: number; uploading?: boolean; error?: string; id?: number };

/** The words sent when Alex sends files and types nothing. */
export const filesOnly = (n: number) => (n === 1 ? "See the attached file." : "See the attached files.");

export function useStaged() {
  const [staged, setStaged] = useState<Staged[]>([]);
  const next = useRef(0);
  const live = useRef(staged);
  live.current = staged;
  useEffect(() => () => live.current.forEach((x) => x.preview && URL.revokeObjectURL(x.preview)), []);
  const patch = (key: number, p: Partial<Staged>) => setStaged((s) => s.map((x) => (x.key === key ? { ...x, ...p } : x)));
  const add = (blob: Blob, name: string) => {
    const key = ++next.current;
    const preview = blob.type.startsWith("image/") ? URL.createObjectURL(blob) : undefined;
    setStaged((s) => [...s, { key, name, blob, preview, sent: 0 }]);
  };
  const addFiles = (files: Iterable<File>) => { for (const f of files) add(f, f.name || "file"); };
  const remove = (key: number) => setStaged((s) => {
    const x = s.find((y) => y.key === key);
    if (x?.preview) URL.revokeObjectURL(x.preview);
    return s.filter((y) => y.key !== key);
  });
  const clear = () => { live.current.forEach((x) => x.preview && URL.revokeObjectURL(x.preview)); setStaged([]); };
  /** Upload every staged file to the chat (one already up from an earlier try isn't sent again).
   *  The ids in order, or null when one failed (its chip says why; Send tries again). */
  const sendAll = async (task: string): Promise<number[] | null> => {
    const ids = await Promise.all(live.current.map(async (x) => {
      if (x.id != null) return x.id;
      patch(x.key, { error: undefined, sent: 0, uploading: true });
      try {
        const a = await upload(task, x.blob, x.name, (f) => patch(x.key, { sent: f }));
        patch(x.key, { id: a.id, sent: 1, uploading: false });
        return a.id;
      } catch (e) {
        patch(x.key, { error: e instanceof Error ? e.message : String(e), uploading: false });
        return null;
      }
    }));
    return ids.every((i) => i != null) ? (ids as number[]) : null;
  };
  return { staged, add, addFiles, remove, clear, sendAll, uploading: staged.some((x) => x.uploading) };
}

type StagedApi = ReturnType<typeof useStaged>;

/** A new task's staged files, uploaded after the capture that made it (todo rrfw). Runs on after
 *  the capture sheet has closed. The capture may still be in the outbox (no answer within a few
 *  seconds), so a refused upload is tried again a few times. Resolves to the names that failed. */
export async function uploadLater(task: string, items: Pick<Staged, "blob" | "name">[]): Promise<string[]> {
  const failed: string[] = [];
  for (const x of items) {
    for (let attempt = 1; ; attempt++) {
      try { await upload(task, x.blob, x.name, () => undefined); break; }
      catch {
        if (attempt >= 6) { failed.push(x.name); break; }
        await new Promise((r) => setTimeout(r, 1500 * attempt));
      }
    }
  }
  return failed;
}

/** The slim attach icons (under a chat's text, beside a new task's Add): Photo (phone and tablet), Record, File; the hidden inputs. */
export function AttachTools({ files, rec, disabled }: { files: StagedApi; rec: ReturnType<typeof useRecorder>; disabled?: boolean }) {
  const touch = useUI().layout !== "desktop";
  const photo = useRef<HTMLInputElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const picked = (input: HTMLInputElement) => { files.addFiles(Array.from(input.files ?? [])); input.value = ""; };
  const btn = "grid size-9 shrink-0 place-items-center rounded-full text-fg-3 transition-colors hover:bg-white/[0.05] hover:text-fg disabled:opacity-40";
  return (
    <span className="flex shrink-0" data-testid="chat-attach">
      {touch && <button type="button" className={btn} disabled={disabled} onClick={() => photo.current?.click()} aria-label="Take a photo" title="Photo" data-testid="attach-photo"><Camera className="size-[18px]" /></button>}
      <button type="button" className={btn} disabled={disabled || rec.recording} onClick={() => void rec.start()} aria-label="Record" title="Record" data-testid="attach-record"><Mic className="size-[18px]" /></button>
      <button type="button" className={btn} disabled={disabled} onClick={() => file.current?.click()} aria-label="Attach files" title="Attach files" data-testid="attach-file"><Paperclip className="size-[18px]" /></button>
      <input ref={photo} type="file" accept="image/*,video/*" capture="environment" hidden onChange={(e) => picked(e.currentTarget)} />
      <input ref={file} type="file" multiple hidden onChange={(e) => picked(e.currentTarget)} data-testid="attach-input" />
    </span>
  );
}

/** Above the box: the recording in progress, and the staged files as chips (upload progress, errors). */
export function StagedFiles({ files, rec }: { files: StagedApi; rec: ReturnType<typeof useRecorder> }) {
  if (!rec.recording && !files.staged.length) return null;
  return (
    <div className="grid gap-2">
      {rec.recording && (
        <div className="flex items-center gap-2 rounded-xl border border-line bg-well px-3 py-2" data-testid="recording">
          <span className="size-2.5 animate-pulse rounded-full bg-late" />
          <span className="flex-1 text-[14px] text-fg tnum">{rec.live ? `Recording ${Math.floor(rec.seconds / 60)}:${pad(rec.seconds % 60)}` : "Starting the microphone…"}</span>
          <Button variant="quiet" size="sm" onClick={() => rec.stop(false)}>Discard</Button>
          <Button variant="primary" size="sm" disabled={!rec.live} onClick={() => rec.stop(true)}><Square />Stop and attach</Button>
        </div>
      )}
      {files.staged.length > 0 && (
        <div className="flex flex-wrap gap-2" data-testid="chat-staged">
          {files.staged.map((x) => (
            <div key={x.key} data-testid="chat-staged-file" title={x.error ?? x.name}
              className={cn("relative flex h-14 max-w-[240px] items-center gap-2.5 overflow-hidden rounded-xl border bg-raised pl-1.5 pr-1", x.error ? "border-line-strong" : "border-line")}>
              {x.preview ? <img src={x.preview} alt="" className="size-11 shrink-0 rounded-lg object-cover" />
                : <span className="grid size-11 shrink-0 place-items-center rounded-lg bg-well text-fg-3">{x.blob.type.startsWith("audio/") ? <Mic className="size-[18px]" /> : <FileText className="size-[18px]" />}</span>}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13.5px] text-fg">{x.name}</span>
                <span className={cn("block truncate text-[12px]", x.error ? "text-fg-2" : "text-fg-3")}>{x.error ?? (x.uploading ? `${Math.round(x.sent * 100)}%` : size(x.blob.size))}</span>
              </span>
              <button type="button" aria-label={`Remove ${x.name}`} disabled={x.uploading} onClick={() => files.remove(x.key)}
                className="grid size-8 shrink-0 place-items-center rounded-md text-fg-3 hover:text-fg disabled:opacity-40"><X className="size-4" /></button>
              {x.uploading && <span className="absolute inset-x-0 bottom-0 h-0.5 bg-fg-3 transition-[width]" style={{ width: `${Math.round(x.sent * 100)}%` }} />}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const size = (n: number) => (n < 1024 ? `${n} B` : n < 1 << 20 ? `${Math.round(n / 1024)} KB` : `${(n / (1 << 20)).toFixed(1)} MB`);

/** Everything a chat composer needs: staged files, the recorder, and drop handlers for the screen. */
export function useChatFiles() {
  const { notify } = useStore();
  const files = useStaged();
  const rec = useRecorder(files.add, (m) => notify({ title: m, tone: "error" }));
  const [over, setOver] = useState(false);
  const has = (e: DragEvent) => e.dataTransfer.types.includes("Files");
  const drop = {
    onDragOver: (e: DragEvent) => { if (has(e)) { e.preventDefault(); setOver(true); } },
    onDragLeave: (e: DragEvent) => { if (e.currentTarget === e.target) setOver(false); },
    onDrop: (e: DragEvent) => { if (!has(e)) return; e.preventDefault(); setOver(false); files.addFiles(Array.from(e.dataTransfer.files)); },
  };
  return { files, rec, over, drop };
}

/** A ReplyBox that takes files like the chat's (todo qtam): the attach buttons, staged chips and
 *  paste. On Send the staged files are uploaded to `task` first, then `onSend(words, ids)` (words
 *  default to "See the attached file." when only files were sent). `kit`: the caller's useChatFiles,
 *  whose `drop` handlers it puts on whatever area should take dropped files. */
export function FilesReplyBox({ task, kit, canAttach, onSend, ...box }: Omit<ComponentProps<typeof ReplyBox>, "onSend" | "above" | "tools" | "ready" | "onPasteFiles"> & {
  task: string;
  kit: ReturnType<typeof useChatFiles>;
  canAttach: boolean;
  onSend: (text: string, files: number[]) => Promise<boolean>;
}) {
  const { loadDetail, loadActivity } = useStore();
  const { files, rec } = kit;
  return (
    <ReplyBox {...box}
      above={canAttach && <StagedFiles files={files} rec={rec} />} tools={canAttach && <AttachTools files={files} rec={rec} />}
      ready={canAttach && files.staged.length > 0 && !files.uploading} onPasteFiles={canAttach ? files.addFiles : undefined}
      onSend={async (m) => {
        if (!canAttach || !files.staged.length) return onSend(m, []);
        if (files.uploading) return false;
        const ids = await files.sendAll(task);
        if (!ids) return false;
        const ok = await onSend(m || filesOnly(ids.length), ids);
        if (ok) { files.clear(); loadDetail(task); loadActivity(task); }
        return ok;
      }} />
  );
}
