/** @vitest-environment jsdom */

import { describe, expect, it } from "vitest";
import { focusInitialElement, getFocusableElements, trapTabKey } from "./focusTrap";

function mount(html: string): HTMLElement {
  const root = document.createElement("div");
  root.tabIndex = -1;
  root.innerHTML = html;
  document.body.appendChild(root);
  return root;
}

describe("focusTrap", () => {
  it("collects tabbable controls and skips disabled ones", () => {
    const root = mount(`
      <button type="button">One</button>
      <button type="button" disabled>Nope</button>
      <input type="hidden" />
      <a href="#next">Two</a>
    `);
    expect(getFocusableElements(root).map((element) => element.textContent)).toEqual(["One", "Two"]);
    root.remove();
  });

  it("focuses the first control and wraps Tab from last to first", () => {
    const root = mount(`
      <button type="button">One</button>
      <button type="button">Two</button>
    `);
    focusInitialElement(root);
    const [first, last] = getFocusableElements(root);
    expect(document.activeElement).toBe(first);

    last.focus();
    const event = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    trapTabKey(event, root);
    expect(event.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(first);
    root.remove();
  });
});
