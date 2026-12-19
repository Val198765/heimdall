"use client";

import { useProjects, type SplitStage } from "./ProjectContext";

export function ProjectStageSelector({
  stage,
  onStageChange,
  onApply,
  allowOos = true,
  disabled = false,
}: {
  stage: SplitStage | "custom";
  onStageChange: (stage: SplitStage | "custom") => void;
  onApply: (start: string, end: string) => void;
  /** OOS is only evaluated on the full layered portfolio after freeze. */
  allowOos?: boolean;
  disabled?: boolean;
}) {
  const { activeProject } = useProjects();
  const splits = activeProject?.splits;
  if (!activeProject || !splits) return null;
  const building = activeProject.status === "building";
  const stages: { key: SplitStage; label: string; range: { start: string; end: string } }[] = [
    { key: "train", label: "Train", range: splits.train },
    { key: "validation", label: "Validation", range: splits.validation },
    { key: "oos", label: "OOS test (one-time)", range: splits.oos },
  ];
  const lockedReason = (key: SplitStage): string | null => {
    if (key !== "oos") return null;
    if (building) return "OOS data is hidden until the project is frozen after layering the full portfolio.";
    if (!allowOos) return "OOS is evaluated only on the full layered portfolio (Portfolio & Layers) after freeze.";
    if (activeProject.oos_evaluated) return "OOS test already evaluated once; project is deploy-only.";
    return null;
  };
  const notice = activeProject.oos_evaluated
    ? {
        tone: "muted",
        text:
          `OOS already evaluated${activeProject.oos_evaluated_at ? ` (${activeProject.oos_evaluated_at.slice(0, 10)})` : ""}` +
          " — one-time only; project is deploy-only.",
      }
    : building
      ? {
          tone: "warning",
          text:
            "OOS data is hidden until freeze. Build/layer the full portfolio, freeze the project, " +
            "then run the one-time OOS test in Portfolio & Layers.",
        }
      : stage === "oos" && allowOos
        ? {
            tone: "warning",
            text: "One-time frozen OOS test: a successful run records the result permanently and unlocks deployment.",
          }
        : !allowOos
          ? {
              tone: "muted",
              text: "OOS is reserved for the one-time full-portfolio test in Portfolio & Layers after the project is frozen.",
            }
          : null;

  return (
    <div
      className="rounded border px-3 py-2"
      style={{
        borderColor: stage === "oos" ? "var(--status-warning, #c98500)" : "var(--border)",
        background: "var(--panel-raised)",
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="panel-label">Evaluation window</span>
          <span className="truncate text-[10.5px]" style={{ color: "var(--text-muted)" }} title={activeProject.name}>
            {activeProject.name}
          </span>
          {stage === "custom" && (
            <span className="rounded px-1.5 py-0.5 text-[9.5px]" style={{ background: "var(--panel)", color: "var(--text-secondary)" }}>
              Custom dates
            </span>
          )}
        </div>
        <div className="flex flex-wrap gap-1.5">
          {stages.map((item) => {
            const lockReason = lockedReason(item.key);
            const locked = lockReason !== null;
            const active = stage === item.key;
            return (
              <button
                key={item.key}
                type="button"
                disabled={disabled || locked}
                onClick={() => {
                  if (locked) return;
                  onStageChange(item.key);
                  onApply(item.range.start, item.range.end);
                }}
                className="rounded px-2 py-1 text-left text-[10.5px] transition-colors"
                style={{
                  background: active ? "var(--series-1)" : "var(--panel)",
                  color: active ? "var(--plane)" : locked ? "var(--text-muted)" : "var(--text-secondary)",
                  opacity: locked ? 0.65 : 1,
                  cursor: locked || disabled ? "not-allowed" : "pointer",
                }}
                title={lockReason ?? `${item.range.start} → ${item.range.end}`}
              >
                <span className="block font-semibold">
                  {item.label}{item.key === "oos" && activeProject.oos_evaluated ? " ✓" : ""}
                </span>
                <span className="tabular block text-[9px] opacity-80">
                  {item.range.start} → {item.range.end}
                </span>
              </button>
            );
          })}
        </div>
      </div>
      {notice && (
        <div
          className="mt-1.5 text-[10.5px]"
          style={{ color: notice.tone === "warning" ? "var(--status-warning, #c98500)" : "var(--text-muted)" }}
        >
          {notice.text}
        </div>
      )}
    </div>
  );
}
