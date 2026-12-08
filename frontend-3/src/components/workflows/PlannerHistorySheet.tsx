/**
 * The `PlannerHistoryEntry` type: a planning run kept in this browser, or one reconstructed from a
 * saved workflow. The history UI itself is `runs/PlanningHistory`. The name is historical: there
 * is no sheet component here any more.
 */
import type { PlannerRun } from "@/stores/plannerHistory";

export type PlannerHistoryEntry = PlannerRun;
export type { PlannerRun };
