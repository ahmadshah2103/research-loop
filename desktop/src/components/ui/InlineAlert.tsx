import type { ReactNode } from "react";

export type InlineAlertVariant = "neutral" | "informative" | "positive" | "notice" | "negative";

interface Props {
  variant?: InlineAlertVariant;
  heading: string;
  children?: ReactNode;
  action?: ReactNode;
}

export function InlineAlert({ variant = "neutral", heading, children, action }: Props) {
  return (
    <div className={`rl-alert rl-alert--${variant}`} role={variant === "negative" ? "alert" : "status"}>
      <div>
        <strong className="rl-alert-heading">{heading}</strong>
        {children ? <div className="rl-alert-content">{children}</div> : null}
      </div>
      {action}
    </div>
  );
}
