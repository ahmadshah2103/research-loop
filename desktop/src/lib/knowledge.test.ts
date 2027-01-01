import { describe, expect, it } from "vitest";
import { escapeHtml, normalizeKnowledge, renderSafeMarkdown } from "./knowledge";

describe("normalizeKnowledge", () => {
  it("parses markdown bullets and objects", () => {
    const fromMarkdown = normalizeKnowledge("- First belief\n- Second belief with https://arxiv.org/abs/1");
    expect(fromMarkdown).toHaveLength(2);
    expect(fromMarkdown[1]?.urls[0]).toContain("arxiv.org");

    const fromObjects = normalizeKnowledge([{ id: "b1", content: "A grounded claim", urls: ["https://example.com"] }]);
    expect(fromObjects[0]?.id).toBe("b1");
    expect(fromObjects[0]?.urls).toEqual(["https://example.com/"]);
  });
});

describe("renderSafeMarkdown", () => {
  it("escapes HTML and drops unsafe links", () => {
    const html = renderSafeMarkdown('Hello <script>alert(1)</script> [x](javascript:alert(1))');
    expect(html).toContain(escapeHtml("<script>alert(1)</script>"));
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("javascript:");
  });

  it("keeps http links", () => {
    const html = renderSafeMarkdown("See [ACORN](https://arxiv.org/abs/2403.04871)");
    expect(html).toContain('href="https://arxiv.org/abs/2403.04871"');
    expect(html).toContain("noopener noreferrer");
  });
});
