export const DEFAULT_PROJECT_START = "2025-06-02";
export const DEFAULT_PROJECT_END = "2026-12-15";

export type DateWindow = { start: string; end: string };
export type DateSplits = {
  train: DateWindow;
  validation: DateWindow;
  oos: DateWindow;
};

/** Four user-entered boundaries: project start, the two stage gates (first day of the next
 * stage), and the final OOS day. Windows are derived contiguously with no overlap or gaps. */
export type DateGates = {
  start: string;
  gate1: string;
  gate2: string;
  end: string;
};

const DAY_MS = 86_400_000;

function dayBefore(iso: string): string {
  return new Date(Date.parse(`${iso}T00:00:00Z`) - DAY_MS).toISOString().slice(0, 10);
}

/** Split an inclusive [start, end] calendar span into Train / Validation / OOS (60/20/20). */
export function autoSplitDates(start: string, end: string): DateSplits | null {
  const startMs = Date.parse(`${start}T00:00:00Z`);
  const endMs = Date.parse(`${end}T00:00:00Z`);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs <= startMs) return null;
  const totalDays = Math.round((endMs - startMs) / DAY_MS) + 1;
  if (totalDays < 3) return null;
  let trainDays = Math.max(1, Math.round(totalDays * 0.6));
  let valDays = Math.max(1, Math.round(totalDays * 0.2));
  if (trainDays + valDays >= totalDays) {
    trainDays = Math.max(1, Math.floor(totalDays / 3));
    valDays = Math.max(1, Math.floor((totalDays - trainDays) / 2));
  }
  const oosDays = Math.max(1, totalDays - trainDays - valDays);
  const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);
  const trainEnd = startMs + (trainDays - 1) * DAY_MS;
  const valStart = trainEnd + DAY_MS;
  const valEnd = valStart + (valDays - 1) * DAY_MS;
  const oosStart = valEnd + DAY_MS;
  const oosEnd = startMs + (trainDays + valDays + oosDays - 1) * DAY_MS;
  return {
    train: { start, end: iso(trainEnd) },
    validation: { start: iso(valStart), end: iso(valEnd) },
    oos: { start: iso(oosStart), end: iso(oosEnd) },
  };
}

export function gatesFromSplits(splits: DateSplits): DateGates {
  return {
    start: splits.train.start,
    gate1: splits.validation.start,
    gate2: splits.oos.start,
    end: splits.oos.end,
  };
}

export function validateDateGates(gates: DateGates): string | null {
  const values = [gates.start, gates.gate1, gates.gate2, gates.end];
  if (values.some((v) => !v)) return "Beginning, both gates and the OOS end date are required.";
  if (!(gates.start < gates.gate1 && gates.gate1 < gates.gate2 && gates.gate2 < gates.end)) {
    return "Keep dates strictly in order: Beginning < Gate 1 (Validation starts) < Gate 2 (OOS starts) < End of OOS.";
  }
  return null;
}

/** Derive contiguous Train / Validation / OOS windows from the four boundary dates. */
export function splitsFromGates(gates: DateGates): DateSplits | null {
  if (validateDateGates(gates)) return null;
  return {
    train: { start: gates.start, end: dayBefore(gates.gate1) },
    validation: { start: gates.gate1, end: dayBefore(gates.gate2) },
    oos: { start: gates.gate2, end: gates.end },
  };
}
