import type { ReactNode } from "react";

export type BadgeTone = "neutral" | "running" | "idle" | "blocked" | "done" | "blue" | "green" | "amber" | "red";

interface Props {
  tone?: BadgeTone;
  children: ReactNode;
}

export function Badge({ tone = "neutral", children }: Props) {
  return <span className={`rl-badge rl-badge--${tone}`}>{children}</span>;
}
