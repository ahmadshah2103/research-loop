import type { ReactNode } from "react";

export type StatusLightVariant = "positive" | "notice" | "negative" | "neutral" | "informative";

interface Props {
  variant?: StatusLightVariant;
  children: ReactNode;
  role?: "status";
}

export function StatusLight({ variant = "neutral", children, role }: Props) {
  return (
    <span className={`s2-status-light s2-status-light--${variant}`} role={role}>
      <span className="s2-status-light-dot" aria-hidden="true" />
      <span>{children}</span>
    </span>
  );
}
