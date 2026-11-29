// The Claude view (docs/design-ground-up-ui.md 4.8) is the `claude` record drawn by ViewScreen (Needs you, Unread,
// Questions, Running, Queued, Finished; the usage line is its header). This file keeps what is around it: the old
// addresses (`seg=`, `project=`) that open the right section or filter, the System page (jobs, projects, the
// outbox: `seg=system`) and the run clock the task page and Today use.
import { ArrowLeft } from "lucide-react";
import { useEffect } from "react";
import { useStore } from "@/data/store";
import type { Run } from "@/data/types";
import { JobsSection } from "@/components/Jobs";
import { OutboxSection } from "@/components/Outbox";
import { ProjectsSection, TICKET_SORT } from "@/components/Pebble";
import { Button } from "@/components/ui/button";
import { elapsedLive, parse } from "@/lib/dates";
import { SEG_PARAM, claudeRedirect } from "@/lib/claudeaddress";
import { go } from "@/lib/router";
import { useTicker } from "@/lib/media";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { ScreenHeader } from "./ScreenHeader";
import { ViewScreen } from "./ViewScreen";

/** A running job's clock: the reply's when Claude is answering Alex, else the run's. */
export function useRunClock(run: Run): string | null {
  const { frozen, now } = useStore();
  const from = run.reply?.status === "running" && run.reply.started ? run.reply.started : run.started;
  const t = useTicker(1000, run.status === "running" && !frozen);
  return from ? elapsedLive(from, frozen ? parse(now).getTime() : t) : null;
}

function System() {
  const ui = useUI();
  const phone = ui.layout === "phone";
  return (
    <div className={cn("mx-auto w-full", phone ? "px-(--pad-x)" : "max-w-(--content-max) px-(--pad-x)")} data-testid="claude-system-page">
      <ScreenHeader sort={TICKET_SORT} title="System" sub="Claude's jobs, projects and the outbox"
        right={<Button variant="ghost" size="sm" className="gap-1.5" onClick={() => go("claude")}><ArrowLeft />Claude</Button>} />
      <div className="grid grid-cols-1 gap-7">
        <JobsSection />
        <ProjectsSection />
        <OutboxSection />
      </div>
    </div>
  );
}

export function Claude() {
  const { route } = useUI();
  const to = claudeRedirect(route.params);
  useEffect(() => { if (to) go(to.screen, null, to.params, true); }, [to?.screen, to && JSON.stringify(to.params)]); // eslint-disable-line react-hooks/exhaustive-deps
  if (to) return null;
  if (route.params.get(SEG_PARAM) === "system") return <System />;
  return <ViewScreen key="claude" slug="claude" />;
}
