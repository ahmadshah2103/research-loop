/** @vitest-environment jsdom */

import { afterEach, describe, expect, it } from "vitest";
import { applyTheme, readTheme, THEME_STORAGE_KEY } from "./theme";

afterEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

describe("theme", () => {
  it("prefers a stored light or dark theme", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "light");
    expect(readTheme()).toBe("light");
    localStorage.setItem(THEME_STORAGE_KEY, "dark");
    expect(readTheme()).toBe("dark");
  });

  it("falls back to prefers-color-scheme when nothing is stored", () => {
    window.matchMedia = ((query: string) =>
      ({
        matches: query.includes("light"),
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      })) as unknown as typeof window.matchMedia;
    expect(readTheme()).toBe("light");
  });

  it("writes the theme onto the document element", () => {
    applyTheme("light");
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.dataset.colorScheme).toBe("light");
  });
});
