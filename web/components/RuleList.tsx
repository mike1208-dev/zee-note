import type { RuleResult } from "@/lib/api";
import { Icon } from "@/components/Icon";

const MARKS: Record<RuleResult["status"], string> = { PASS: "ok", FAIL: "bad", WARN: "warn", SKIP: "off" };

// A rule that failed says why and quotes the text, so it's clear what to fix
export function RuleList({ rules }: { rules: RuleResult[] }) {
  return (
    <ul className="rules">
      {rules.map((rule, i) => {
        const problem = rule.status === "FAIL" || rule.status === "WARN";
        return (
          <li key={`${rule.id}-${i}`}>
            <span className={`tag ${MARKS[rule.status]}`} style={{ padding: 3 }} aria-label={rule.status}>
              <Icon name={rule.status === "PASS" ? "check" : rule.status === "SKIP" ? "next" : "alert"} size={11} />
            </span>
            <span>
              <span className={rule.status === "SKIP" ? "soft" : problem ? "strong" : ""}>{rule.title}</span>
              {problem && (rule.message || rule.where) && (
                <span className="why">
                  {rule.message} {rule.where}
                </span>
              )}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
