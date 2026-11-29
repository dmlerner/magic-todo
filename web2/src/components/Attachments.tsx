// Attachments (todo task fmpa): photos, voice recordings and any other files on a task. Every task
// page has the section; files go straight to the server (POST /api/tasks/ID/attachments, the raw
// bytes), which keeps them in data/attachments/ in Drive and tells Claude about them when the task
// is Claude's. Not queued offline: a photo is too big for the outbox, so the buttons wait for the server.
import { Camera, Mic, Paperclip, Square, X } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { enc } from "@/data/api";
import { useStore } from "@/data/store";
import type { Artifact, Task } from "@/data/types";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { ArtifactList } from "./Activity";

type Upload = { key: number; name: string; sent: number; total: number; error?: string };

/** Send one file; `onProgress` gets the fraction sent. Resolves with the stored attachment. */
export function upload(task: string, file: Blob, name: string, onProgress: (f: number) => void): Promise<Artifact> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("POST", `/api/tasks/${enc(task)}/attachments?filename=${enc(name)}`);
    x.withCredentials = true;
    if (file.type) x.setRequestHeader("Content-Type", file.type);
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => {
      let body: { error?: string } & Partial<Artifact> = {};
      try { body = JSON.parse(x.responseText); } catch { /* not JSON */ }
      if (x.status === 201) resolve(body as Artifact);
      else reject(new Error(body.error ?? (x.status >= 502 ? "The server is down" : `HTTP ${x.status}`)));
    };
    x.onerror = () => reject(new Error("Can't reach the server"));
    x.send(file);
  });
}

export const pad = (n: number) => String(n).padStart(2, "0");
function recordingName(type: string) {
  const d = new Date();
  const ext = type.includes("mp4") ? "m4a" : type.includes("ogg") ? "ogg" : "webm";
  return `Recording ${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}.${pad(d.getMinutes())}.${pad(d.getSeconds())}.${ext}`;
}
const RECORD_TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];

/** Voice recording with MediaRecorder: start asks for the microphone, stop hands back the clip.
 *  `recording` is true from the tap; `live` only once the recorder really runs (its start event,
 *  which can come a second or more later): the clock counts from then and Stop and attach waits
 *  for it, since a recorder stopped before it ran hands back nothing (MTD-ogg1d9). A clip with no
 *  sound in it says so instead of vanishing. */
export function useRecorder(onClip: (b: Blob, name: string) => void, onError: (m: string) => void) {
  const rec = useRef<MediaRecorder | null>(null);
  const keep = useRef(true);
  const [since, setSince] = useState<number | null>(null);
  const [live, setLive] = useState(false);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (since === null) return;
    const h = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(h);
  }, [since]);
  useEffect(() => () => { keep.current = false; rec.current?.stop(); }, []); // leaving the page drops a recording in progress

  const start = async () => {
    if (!window.isSecureContext) { onError("Recording needs the https (tailnet) address of the app"); return; }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") { onError("This browser can't record audio"); return; }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      onError("No microphone: allow it for this app and try again");
      return;
    }
    const mimeType = RECORD_TYPES.find((t) => MediaRecorder.isTypeSupported(t));
    const r = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    const chunks: Blob[] = [];
    r.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    r.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      rec.current = null;
      setSince(null);
      setLive(false);
      const type = (r.mimeType || mimeType || "audio/webm").split(";")[0];
      if (!keep.current) return;
      if (chunks.length) onClip(new Blob(chunks, { type }), recordingName(type));
      else onError("Nothing was recorded: the microphone sent no sound. Try again");
    };
    r.onstart = () => { setLive(true); setSince(Date.now()); setNow(Date.now()); };
    keep.current = true;
    rec.current = r;
    r.start(1000);
    setSince(Date.now());
    setNow(Date.now());
  };
  const stop = (save: boolean) => { keep.current = save; rec.current?.stop(); };
  return { recording: since !== null, live, seconds: since === null || !live ? 0 : Math.floor((now - since) / 1000), start, stop };
}

/** The Attachments section: what is attached (photos as thumbnails, recordings with a player,
 *  any file tappable) and the buttons that add more. `artifacts`: the page's artifact list, of
 *  which the attached ones are shown. */
export function Attachments({ task, artifacts }: { task: Task; artifacts: Artifact[] }) {
  const { readOnly, online, loadDetail, loadActivity, notify } = useStore();
  const ui = useUI();
  const mine = artifacts.filter((a) => a.attached);
  const [uploads, setUploads] = useState<Upload[]>([]);
  const nextKey = useRef(0);
  const photo = useRef<HTMLInputElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const refresh = () => { loadDetail(task.id); loadActivity(task.id); };

  const send = (blob: Blob, name: string) => {
    const key = ++nextKey.current;
    setUploads((u) => [...u, { key, name, sent: 0, total: blob.size }]);
    upload(task.id, blob, name, (f) => setUploads((u) => u.map((x) => (x.key === key ? { ...x, sent: f } : x))))
      .then(() => { setUploads((u) => u.filter((x) => x.key !== key)); refresh(); })
      .catch((e: Error) => setUploads((u) => u.map((x) => (x.key === key ? { ...x, error: e.message } : x))));
  };
  const picked = (input: HTMLInputElement | null) => {
    for (const f of Array.from(input?.files ?? [])) send(f, f.name);
    if (input) input.value = "";
  };
  const rec = useRecorder(send, (m) => notify({ title: m, tone: "error" }));
  const remove = async (a: Artifact) => {
    try {
      const r = await fetch(`/api/attachments/${a.id}`, { method: "DELETE", credentials: "same-origin" });
      if (!r.ok) throw new Error(((await r.json().catch(() => ({}))) as { error?: string }).error ?? `HTTP ${r.status}`);
      refresh();
    } catch (e) {
      notify({ title: `Couldn't remove ${a.label}`, detail: e instanceof Error ? e.message : String(e), tone: "error" });
    }
  };
  const can = !readOnly && online;
  const touch = ui.layout !== "desktop";
  const [over, setOver] = useState(false); // files dragged over the section (desktop)
  const files = (e: DragEvent) => can && e.dataTransfer.types.includes("Files");

  return (
    <section data-testid="attachments" className={cn("rounded-xl transition-shadow", over && "shadow-[0_0_0_2px_var(--color-accent)]")}
      onDragOver={(e) => { if (files(e)) { e.preventDefault(); setOver(true); } }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { if (!files(e)) return; e.preventDefault(); setOver(false); for (const f of Array.from(e.dataTransfer.files)) send(f, f.name); }}>
      <div className="mb-2.5 flex items-center gap-3">
        <h3 className="text-[13px] font-semibold text-fg-2">Files</h3>
        {mine.length > 0 && <span className="ml-auto text-[13px] text-fg-3 tnum">{mine.length}</span>}
      </div>
      {mine.length > 0 && <div className="mb-2"><ArtifactList artifacts={mine} task={task.id} onRemove={can ? remove : undefined} /></div>}
      {uploads.length > 0 && (
        <div className="mb-2 border-y border-line [&>*+*]:border-t [&>*+*]:border-line" data-testid="uploads">
          {uploads.map((u) => (
            <div key={u.key} className="flex min-h-[48px] items-center gap-3 px-4 py-2">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] text-fg">{u.name}</span>
                {u.error ? <span className="block text-[12.5px] text-fg-2">{u.error}</span>
                  : <span className="mt-1 block h-1 overflow-hidden rounded bg-well"><span className="block h-full bg-fg-3 transition-[width]" style={{ width: `${Math.round(u.sent * 100)}%` }} /></span>}
              </span>
              {u.error && <button type="button" aria-label="Dismiss" onClick={() => setUploads((x) => x.filter((y) => y.key !== u.key))} className="grid size-9 place-items-center text-fg-3 hover:text-fg"><X className="size-4" /></button>}
            </div>
          ))}
        </div>
      )}
      {rec.recording ? (
        <div className="flex items-center gap-2 rounded-xl border border-line bg-well px-3 py-2" data-testid="recording">
          <span className="size-2.5 animate-pulse rounded-full bg-late" />
          <span className="flex-1 text-[14px] text-fg tnum">{rec.live ? `Recording ${Math.floor(rec.seconds / 60)}:${pad(rec.seconds % 60)}` : "Starting the microphone…"}</span>
          <Button variant="quiet" size="sm" onClick={() => rec.stop(false)}>Discard</Button>
          <Button variant="primary" size="sm" disabled={!rec.live} onClick={() => rec.stop(true)}><Square />Stop and attach</Button>
        </div>
      ) : (
        <div className={cn("flex flex-wrap gap-2", !can && "opacity-60")}>
          {touch && <Button variant="secondary" size="sm" disabled={!can} onClick={() => photo.current?.click()} data-testid="attach-photo"><Camera />Photo</Button>}
          <Button variant="secondary" size="sm" disabled={!can} onClick={() => void rec.start()} data-testid="attach-record"><Mic />Record</Button>
          <Button variant="secondary" size="sm" disabled={!can} onClick={() => file.current?.click()} data-testid="attach-file"><Paperclip />{touch ? "File" : "Attach files"}</Button>
          {!online && <span className="self-center text-[12.5px] text-fg-3">Attaching needs the server</span>}
        </div>
      )}
      <input ref={photo} type="file" accept="image/*,video/*" capture="environment" hidden onChange={(e) => picked(e.currentTarget)} />
      <input ref={file} type="file" multiple hidden onChange={(e) => picked(e.currentTarget)} data-testid="attach-input" />
    </section>
  );
}
