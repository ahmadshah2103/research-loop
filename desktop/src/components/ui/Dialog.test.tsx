/** @vitest-environment jsdom */

import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Dialog } from "./Dialog";

afterEach(() => {
  cleanup();
});

function DrawerHarness({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <>
      <button type="button">Open settings</button>
      <Dialog open={open} title="Settings" labelledBy="settings-title" variant="drawer" onClose={onClose}>
        <button type="button">Show</button>
        <button type="button">Save</button>
        <button type="button">Done</button>
      </Dialog>
    </>
  );
}

describe("Dialog focus trap", () => {
  it("moves focus into an open drawer", () => {
    const opener = document.createElement("button");
    opener.textContent = "Open settings";
    document.body.appendChild(opener);
    opener.focus();

    render(
      <Dialog open title="Settings" labelledBy="settings-title" variant="drawer" onClose={() => undefined}>
        <button type="button">Show</button>
        <button type="button">Done</button>
      </Dialog>,
    );

    const dialog = screen.getByRole("dialog", { name: "Settings" });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Show" }));
    opener.remove();
  });

  it("traps Tab and Shift+Tab inside the drawer", async () => {
    const user = userEvent.setup();
    render(<DrawerHarness open onClose={() => undefined} />);

    const show = screen.getByRole("button", { name: "Show" });
    const done = screen.getByRole("button", { name: "Done" });
    expect(document.activeElement).toBe(show);

    await user.tab();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Save" }));
    await user.tab();
    expect(document.activeElement).toBe(done);
    await user.tab();
    expect(document.activeElement).toBe(show);

    await user.tab({ shift: true });
    expect(document.activeElement).toBe(done);
  });

  it("closes on Escape and restores focus to the opener", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const { rerender } = render(<DrawerHarness open={false} onClose={onClose} />);
    const opener = screen.getByRole("button", { name: "Open settings" });
    opener.focus();

    rerender(<DrawerHarness open onClose={onClose} />);
    expect(screen.getByRole("dialog", { name: "Settings" })).toBeTruthy();

    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);

    rerender(<DrawerHarness open={false} onClose={onClose} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });
});
