import { describe, expect, it } from "vitest";
import { engineKind, isTauri } from "./tauri";

describe("tauri helpers", () => {
  it("treats a missing Tauri runtime as browser mode", () => {
    expect(isTauri()).toBe(false);
  });

  it("labels bundled, external, and offline engines", () => {
    expect(engineKind({ running: true, spawned_by_app: true, source: "bundled", binary: null, message: "" }, true)).toBe(
      "bundled",
    );
    expect(engineKind({ running: true, spawned_by_app: false, source: "external", binary: null, message: "" }, true)).toBe(
      "external",
    );
    expect(engineKind(null, false)).toBe("offline");
  });
});
