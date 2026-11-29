// The sidebar's and Browse's Lists as a folder tree (todo 84aj; the model is data/foldertree.ts, the design
// docs/design-ground-up-ui.md 3.5 "The folder tree"). The plain lists (Inbox, coffee, housekeeper...) first, then the
// areas of life/ with their subfolders and projects. Each node folds (remembered on this device, useTreeFolds); the
// node on screen and the ones above it are always open. A count is the open tasks in the node and below it; a node
// with only chats shows their count with a bubble and opens them (`is:chat`), one with only tickets opens its project.
import { ChevronRight, FolderClosed, FolderGit2, MessageCircle, type LucideIcon } from "lucide-react";
import { useMemo } from "react";
import { listTree, pathToQuery, type TreeNode } from "@/data/foldertree";
import { usePebbleMaybe } from "@/data/pebble";
import { indexById, isShown } from "@/data/selectors";
import { useStore } from "@/data/store";
import { PROJECT_PARAM } from "@/lib/claudeaddress";
import { quoteValue, termValue } from "@/lib/filter";
import { parse } from "@/lib/query";
import { useTreeAll, useTreeFolds } from "@/lib/prefs";
import { href } from "@/lib/router";
import { cn } from "@/lib/utils";
import { useUI } from "@/ui-state";
import { listIcon } from "./Nav";

/** The tree, the plain lists, which nodes are open and where the screen is. */
export function useListTree() {
  const { tasks, lists, now, folders } = useStore();
  const ui = useUI();
  const pebble = usePebbleMaybe()?.view?.projects;
  const [all, setAll] = useTreeAll();
  const [isOpen, setOpen] = useTreeFolds("side");
  const tree = useMemo(() => {
    const byId = indexById(tasks);
    const open = tasks.filter((t) => !t.parent && !t.chat && isShown(t, byId, now));
    const chats = tasks.filter((t) => !t.parent && t.chat && !t.archived && t.status === "open");
    const tickets = Object.fromEntries((pebble ?? []).map((p) => [p.key, p.counts.open + p.counts.in_progress + p.counts.blocked]));
    return listTree({ tasks: open, chats, lists, projects: folders, tickets, all });
  }, [tasks, now, lists, folders, pebble, all]);
  // the screen's query as a node's: one list value written the way the tree writes it, a chats node without its is:chat
  const q = ui.route.screen === "all" ? (ui.route.params.get("q") ?? "").trim() : "";
  const base = q.replace(/\s+is:chat$/i, ""), ts = parse(base);
  const want = ts.length === 1 && ts[0].key === "list" && !ts[0].neg ? `list:${ts[0].values.map(quoteValue).join(",")}` : base;
  const here = (q && pathToQuery(tree.nodes, want)) || [];
  const shown = (n: TreeNode) => isOpen(n.id) || here.slice(0, -1).includes(n.id);
  const toggle = (n: TreeNode) => setOpen(n.id, !shown(n));
  return { ...tree, here, shown, toggle, all, setAll, onList: termValue(q, "list") };
}

/** Where a node goes: its tasks; with none, its chats; with neither, its project's tickets. */
export function nodeHref(n: TreeNode): string {
  if (!n.total.tasks && n.total.chats) return href("all", null, { q: `${n.query} is:chat` });
  if (!n.total.tasks && n.total.tickets && n.key) return href("claude", null, { [PROJECT_PARAM]: n.key });
  return href("all", null, { q: n.query });
}

/** What a node's count says, for its tooltip. */
export const nodeTitle = (n: TreeNode) => {
  const p = (k: number, w: string) => (k ? [`${k} ${w}${k === 1 ? "" : "s"}`] : []);
  const say = [...p(n.total.tasks, "open task"), ...p(n.total.chats, "chat"), ...p(n.total.tickets, "ticket")].join(", ");
  return `${n.rel !== null ? `life/${n.rel}` : n.name}${say ? `: ${say}` : ""}`;
};

export const nodeIcon = (n: TreeNode, depth: number): LucideIcon => (n.key ? FolderGit2 : depth === 0 ? listIcon(n.list ?? n.name) : FolderClosed);

/** The count beside a node: its open tasks, or its chats with a bubble. */
export function NodeCount({ n }: { n: TreeNode }) {
  if (n.total.tasks) return <span className="text-[12.5px] text-fg-3 tnum">{n.total.tasks}</span>;
  if (n.total.chats) return <span className="flex items-center gap-0.5 text-[12px] text-fg-4 tnum"><MessageCircle className="size-3" />{n.total.chats}</span>;
  return null;
}

/** The sidebar's rows of the tree. */
export function SideTree({ nodes, depth = 0, t }: { nodes: TreeNode[]; depth?: number; t: ReturnType<typeof useListTree> }) {
  return (
    <>
      {nodes.map((n) => {
        const kids = n.children.length > 0, open = kids && t.shown(n), on = t.here[t.here.length - 1] === n.id;
        const Icon = nodeIcon(n, depth);
        const drop = n.key && !n.deep ? n.key : n.list ?? undefined;
        return (
          <div key={n.id} data-testid="sidebar-node" data-node={n.id} data-open={open || undefined}>
            <div className="flex items-center" style={{ paddingLeft: depth * 14 }}>
              {kids ? (
                <button type="button" onClick={() => t.toggle(n)} aria-expanded={open} aria-label={`${open ? "Fold" : "Open"} ${n.name}`} data-testid="sidebar-node-fold"
                  className="grid size-6 shrink-0 place-items-center rounded-md text-fg-4 hover:bg-white/[0.06] hover:text-fg-2 pointer-coarse:size-9">
                  <ChevronRight className={cn("size-3.5 transition-transform duration-150", open && "rotate-90")} />
                </button>
              ) : <span className="w-6 shrink-0 pointer-coarse:w-9" />}
              <a href={nodeHref(n)} aria-current={on ? "page" : undefined} data-drop-list={drop} title={nodeTitle(n)}
                className={cn("group flex h-8 min-w-0 flex-1 items-center gap-2 rounded-lg pl-1.5 pr-2.5 text-[14px] transition-colors pointer-coarse:h-11", on ? "bg-white/[0.08] text-fg" : "text-fg-2 hover:bg-white/[0.04] hover:text-fg")}>
                <Icon className={cn("size-4 shrink-0", on ? "text-fg" : "text-fg-3")} />
                <span className="flex-1 truncate">{n.name}</span>
                <NodeCount n={n} />
              </a>
            </div>
            {open && <SideTree nodes={n.children} depth={depth + 1} t={t} />}
          </div>
        );
      })}
    </>
  );
}

/** Every node, depth first, with its depth (Browse with something typed lists them all, flat). */
export function flatNodes(nodes: TreeNode[], depth = 0): { n: TreeNode; depth: number }[] {
  return nodes.flatMap((n) => [{ n, depth }, ...flatNodes(n.children, depth + 1)]);
}

/** The nodes drawn while not typing: each open node's children follow it. */
export function visibleNodes(nodes: TreeNode[], shown: (n: TreeNode) => boolean, depth = 0): { n: TreeNode; depth: number }[] {
  return nodes.flatMap((n) => [{ n, depth }, ...(shown(n) ? visibleNodes(n.children, shown, depth + 1) : [])]);
}
