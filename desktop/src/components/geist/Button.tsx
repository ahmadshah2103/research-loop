import type { ButtonHTMLAttributes, ReactNode } from "react";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "accent" | "quiet" | "negative";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  children: ReactNode;
}

function resolveVariant(variant: ButtonVariant): "primary" | "secondary" | "ghost" | "danger" {
  if (variant === "accent") {
    return "primary";
  }
  if (variant === "quiet") {
    return "ghost";
  }
  if (variant === "negative") {
    return "danger";
  }
  return variant;
}

export function Button({ variant = "secondary", className = "", children, type = "button", ...rest }: Props) {
  return (
    <button type={type} className={`geist-button geist-button--${resolveVariant(variant)} ${className}`.trim()} {...rest}>
      {children}
    </button>
  );
}

export function ActionButton({
  quiet = true,
  className = "",
  children,
  type = "button",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { quiet?: boolean; children: ReactNode }) {
  return (
    <button
      type={type}
      className={`geist-button ${quiet ? "geist-button--secondary" : "geist-button--primary"} geist-button--small ${className}`.trim()}
      {...rest}
    >
      {children}
    </button>
  );
}
