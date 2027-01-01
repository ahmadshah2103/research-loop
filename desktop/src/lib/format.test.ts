import { describe, expect, it } from "vitest";
import {
  canContinue,
  canStart,
  canStop,
  formatElapsed,
  formatErrorRate,
  formatTokens,
  maskSecret,
  splitApiKeys,
} from "./format";

describe("formatElapsed", () => {
  it("formats seconds, minutes, and hours", () => {
    expect(formatElapsed(9)).toBe("9s");
    expect(formatElapsed(75)).toBe("1m 15s");
    expect(formatElapsed(3723)).toBe("1h 02m");
  });
});

describe("formatTokens", () => {
  it("compacts large counts", () => {
    expect(formatTokens(842)).toBe("842");
    expect(formatTokens(184_220)).toBe("184.2k");
  });
});

describe("formatErrorRate", () => {
  it("treats fractions as percentages", () => {
    expect(formatErrorRate(0.031)).toBe("3.1%");
    expect(formatErrorRate(0)).toBe("0.0%");
  });
});

describe("maskSecret", () => {
  it("never returns the original secret", () => {
    const secret = "AIzaSyFullSecretValue9999";
    const masked = maskSecret(secret);
    expect(masked).not.toBe(secret);
    expect(masked.includes("FullSecret")).toBe(false);
    expect(masked.endsWith("9999")).toBe(true);
  });
});

describe("splitApiKeys", () => {
  it("splits commas and newlines", () => {
    expect(splitApiKeys(" one, two\nthree ")).toEqual(["one", "two", "three"]);
  });
});

describe("status actions", () => {
  it("maps controls to lifecycle state", () => {
    expect(canStart("stopped")).toBe(true);
    expect(canStop("running")).toBe(true);
    expect(canContinue("paused")).toBe(true);
    expect(canStop("completed")).toBe(false);
  });
});
