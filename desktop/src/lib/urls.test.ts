import { describe, expect, it } from "vitest";
import { hostnameOf, safeHttpUrl } from "./urls";

describe("safeHttpUrl", () => {
  it("allows http and https only", () => {
    expect(safeHttpUrl("https://arxiv.org/abs/2403.04871")).toContain("https://arxiv.org/");
    expect(safeHttpUrl("javascript:alert(1)")).toBeNull();
    expect(safeHttpUrl("file:///etc/passwd")).toBeNull();
    expect(safeHttpUrl("not a url")).toBeNull();
  });
});

describe("hostnameOf", () => {
  it("strips www", () => {
    expect(hostnameOf("https://www.qdrant.tech/docs")).toBe("qdrant.tech");
  });
});
