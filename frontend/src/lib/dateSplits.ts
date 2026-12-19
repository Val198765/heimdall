export type DateWindow = { start: string; end: string };
export type DateSplits = {
  train: DateWindow;
  validation: DateWindow;
  oos: DateWindow;
};

/** Split an inclusive [start, end] calendar span into Train / Validation / OOS (60/20/20). */
export function autoSplitDates(start: string, end: string): DateSplits | null {
  const startMs = Date.parse(`${start}T00:00:00Z`);
  const endMs = Date.parse(`${end}T00:00:00Z`);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) return null;
  const totalDays = Math.round((endMs - startMs) / 86_400_000) + 1;
  if (totalDays < 3) return null;
  let trainDays = Math.max(1, Math.round(totalDays * 0.6));
  let valDays = Math.max(1, Math.round(totalDays * 0.2));
  if (trainDays + valDays >= totalDays) {
    trainDays = Math.max(1, Math.floor(totalDays / 3));
    valDays = Math.max(1, Math.floor((totalDays - trainDays) / 2));
  }
  const oosDays = Math.max(1, totalDays - trainDays - valDays);
  const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);
  const trainEnd = startMs + (trainDays - 1) * 86_400_000;
  const valStart = trainEnd + 86_400_000;
  const valEnd = valStart + (valDays - 1) * 86_400_000;
  const oosStart = valEnd + 86_400_000;
  const oosEnd = startMs + (trainDays + valDays + oosDays - 1) * 86_400_000;
  return {
    train: { start, end: iso(trainEnd) },
    validation: { start: iso(valStart), end: iso(valEnd) },
    oos: { start: iso(oosStart), end: iso(oosEnd) },
  };
}

export function validateDateSplits(splits: DateSplits): string | null {
  const values = [
    splits.train.start,
    splits.train.end,
    splits.validation.start,
    splits.validation.end,
    splits.oos.start,
    splits.oos.end,
  ];
  if (values.some((v) => !v)) return "All six train/validation/OOS dates are required.";
  if (
    !(splits.train.start < splits.train.end) ||
    !(splits.train.end < splits.validation.start) ||
    !(splits.validation.start < splits.validation.end) ||
    !(splits.validation.end < splits.oos.start) ||
    !(splits.oos.start < splits.oos.end)
  ) {
    return "Keep the windows chronological: Train end < Validation start and Validation end < OOS start, with start < end in each.";
  }
  return null;
}
