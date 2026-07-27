"use client";

import type { ReactNode } from "react";

/** A native <details>/<summary> disclosure, styled to match the app's panel-label headers --
 * zero JS state needed, keyboard/accessibility comes for free. Used to tuck power-user controls
 * (advanced return models, robustness checks, out-of-sample testing) out of the way by default
 * so the primary "pick a method, run it" flow isn't buried under every option at once. */
export function Collapsible({
  title,
  subtitle,
  badge,
  defaultOpen = false,
  children,
}: {
  title: string;
  subtitle?: string;
  badge?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <details className="group" open={defaultOpen}>
      <summary
        className="flex cursor-pointer list-none items-center justify-between gap-2 py-0.5 [&::-webkit-details-marker]:hidden"
      >
        <div className="flex items-center gap-2">
          <svg
            width="10"
            height="10"
            viewBox="0 0 10 10"
            className="shrink-0 transition-transform group-open:rotate-90"
            style={{ color: "var(--text-muted)" }}
          >
            <path d="M2 1 L8 5 L2 9 Z" fill="currentColor" />
          </svg>
          <span className="panel-label">{title}</span>
          {badge}
        </div>
        {subtitle && (
          <span className="text-[11px]" style={{ color: "var(--text-muted)" }}>
            {subtitle}
          </span>
        )}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}
