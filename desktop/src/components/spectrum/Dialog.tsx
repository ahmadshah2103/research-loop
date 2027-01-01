import { useEffect, type ReactNode } from "react";

interface Props {
  open: boolean;
  title: string;
  labelledBy: string;
  variant?: "modal" | "drawer";
  onClose: () => void;
  children: ReactNode;
}

export function Dialog({ open, title, labelledBy, variant = "modal", onClose, children }: Props) {
  useEffect(() => {
    if (!open) {
      return;
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  return (
    <>
      <div className="s2-underlay" onClick={onClose} />
      <div
        className={variant === "drawer" ? "s2-drawer" : "s2-dialog"}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
      >
        <h2 id={labelledBy}>{title}</h2>
        {children}
      </div>
    </>
  );
}
