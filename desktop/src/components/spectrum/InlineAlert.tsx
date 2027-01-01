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
    <div className={`s2-inline-alert s2-inline-alert--${variant}`} role={variant === "negative" ? "alert" : "status"}>
      <div>
        <strong className="s2-inline-alert-heading">{heading}</strong>
        {children ? <div className="s2-inline-alert-content">{children}</div> : null}
      </div>
      {action}
    </div>
  );
}
