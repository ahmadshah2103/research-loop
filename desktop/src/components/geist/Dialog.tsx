import { useEffect, useRef, type ReactNode } from "react";
import { focusInitialElement, trapTabKey } from "../../lib/focusTrap";

interface Props {
  open: boolean;
  title: string;
  labelledBy: string;
  variant?: "modal" | "drawer";
  onClose: () => void;
  children: ReactNode;
}

export function Dialog({ open, title, labelledBy, variant = "modal", onClose, children }: Props) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const restoreFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) {
      return;
    }
    restoreFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const dialog = dialogRef.current;
    if (dialog) {
      focusInitialElement(dialog);
    }

    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (dialogRef.current) {
        trapTabKey(event, dialogRef.current);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      const restore = restoreFocusRef.current;
      restoreFocusRef.current = null;
      if (restore && document.contains(restore)) {
        restore.focus();
      }
    };
  }, [open]);

  if (!open) {
    return null;
  }

  return (
    <>
      <div className="geist-underlay" onClick={onClose} />
      <div
        ref={dialogRef}
        className={variant === "drawer" ? "geist-drawer" : "geist-dialog"}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        tabIndex={-1}
      >
        <div className="geist-dialog-head">
          <h2 id={labelledBy}>{title}</h2>
          <kbd className="geist-kbd">Esc</kbd>
        </div>
        {children}
      </div>
    </>
  );
}
