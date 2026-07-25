export function StatTile({
  label,
  value,
  tone = "neutral",
}: {
  label: string;
  value: string;
  tone?: "neutral" | "good" | "bad";
}) {
  const color =
    tone === "good" ? "var(--status-good)" : tone === "bad" ? "var(--status-critical)" : "var(--text-primary)";
  return (
    <div>
      <div className="tabular text-lg font-semibold" style={{ color }}>
        {value}
      </div>
      <div className="panel-label mt-0.5">{label}</div>
    </div>
  );
}
