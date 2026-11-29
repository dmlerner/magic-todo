import { useSyncExternalStore } from "react";
import { DEFAULT_SORT, readSort, subscribeSort, type Sort } from "./sort";

/** The sort chosen for a screen (lib/sort), re-rendering when any screen's choice changes. */
export const useSort = (screen: string): Sort => useSyncExternalStore(subscribeSort, () => readSort(screen), () => DEFAULT_SORT);
