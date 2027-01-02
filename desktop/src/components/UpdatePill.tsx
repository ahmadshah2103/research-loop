import type { AppUpdaterState } from "../hooks/useAppUpdater";

interface Props {
  updater: AppUpdaterState;
}

export function UpdatePill({ updater }: Props) {
  const show =
    updater.status === "available" || updater.status === "downloading" || updater.status === "ready";
  if (!show || !updater.availableVersion) {
    return null;
  }

  const busy = updater.status === "downloading" || updater.status === "ready";
  const label =
    updater.status === "downloading"
      ? `Updating… ${updater.progress}%`
      : updater.status === "ready"
        ? "Restarting…"
        : `Update v${updater.availableVersion.replace(/^v/, "")}`;

  return (
    <div className="update-pill-row">
      <button
        type="button"
        className="update-pill"
        disabled={busy}
        onClick={() => void updater.installAndRestart()}
      >
        {label}
      </button>
    </div>
  );
}
