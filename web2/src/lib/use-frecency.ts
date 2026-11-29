import { useSyncExternalStore } from "react";
import { picks, subscribe } from "./frecency";

/** Re-render on frecency picks; returns a number that changes with them (a memo dependency). */
export const useFrecency = (): number => useSyncExternalStore(subscribe, picks);
