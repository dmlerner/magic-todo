// One icon per verb (the table's names are in src/verbs.ts; this is kept apart so the table stays plain data that
// node can load in tests). Every surface drawn from SURFACES takes its icon from here.
import {
  Archive, CalendarDays, Check, CornerDownRight, ExternalLink, EyeOff, Flag, FolderClosed, Hash, Link, ListPlus, Lock, Maximize, Maximize2, MessageCircle, MessageSquareReply,
  Moon, PenLine, Pin, Repeat2, Sparkle, Undo2, type LucideIcon,
} from "lucide-react";

export const VERB_ICONS: Record<string, LucideIcon> = {
  done: Check, notdone: Undo2, snooze: Moon, move: CornerDownRight, claude: Sparkle, priority: Flag, archive: Archive,
  due: CalendarDays, repeat: Repeat2, list: FolderClosed, tags: Hash, subtask: ListPlus, rename: PenLine, block: Lock,
  seen: Check, reply: MessageSquareReply, chat: MessageCircle, undo: Undo2,
  hide: EyeOff, full: Maximize2, fullalways: Maximize, popout: ExternalLink, pin: Pin, link: Link,
};

/** The verb's icon, or Check for one without its own. */
export const verbIcon = (id: string): LucideIcon => VERB_ICONS[id.split(":")[0]] ?? Check;
