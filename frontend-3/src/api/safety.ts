/** Tool safety rules (Settings → Tool safety). Everything ships switched off. */
import { del, get, patch, post } from "./client";

const B = "/api/safety-rules";
const e = encodeURIComponent;

export interface SafetyRule {
  id: string;
  title: string;
  rule: string;
  strictness: string;
  applies_to: string[];
  enabled: boolean;
  builtin: boolean;
  sort?: number | undefined;
}

export interface SafetyRuleInput {
  title: string;
  rule: string;
  strictness?: string | undefined;
  applies_to?: string[] | undefined;
  enabled?: boolean | undefined;
}

export interface SafetyPayload {
  rules: SafetyRule[];
  /** Where a rule can apply: guiding the AI while it designs, or screening a request before code is built. */
  points: Array<{ id: string; kind: "guidance" | "screen"; label: string; detail: string }>;
  /** What each strictness means for guidance and for screens. */
  strictness: Array<{ id: string; label: string; guidance: string; screen: string }>;
  summary: { active_rules: number; points_in_use: number };
}

export const safetyApi = {
  list: () => get<SafetyPayload>(B),
  create: (body: SafetyRuleInput) => post<SafetyRule>(B, body),
  update: (id: string, body: Partial<SafetyRuleInput>) => patch<SafetyRule>(`${B}/${e(id)}`, body),
  remove: (id: string) => del<{ deleted: string }>(`${B}/${e(id)}`),
  turnAllOff: () => post<SafetyPayload & { turned_off: number }>(`${B}/turn-off`),
};
