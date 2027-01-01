import type { ButtonHTMLAttributes, ReactNode } from "react";

export type ButtonVariant = "accent" | "primary" | "secondary" | "negative" | "quiet";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  children: ReactNode;
}

export function Button({ variant = "secondary", className = "", children, ...rest }: Props) {
  return (
    <button type="button" className={`s2-button s2-button--${variant} ${className}`.trim()} {...rest}>
      {children}
    </button>
  );
}

export function ActionButton({
  quiet = true,
  className = "",
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { quiet?: boolean; children: ReactNode }) {
  return (
    <button
      type="button"
      className={`s2-action-button ${quiet ? "s2-action-button--quiet" : ""} ${className}`.trim()}
      {...rest}
    >
      {children}
    </button>
  );
}
