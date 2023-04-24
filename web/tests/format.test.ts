import { describe, expect, it } from "vitest";

import { breakerTone, clampWeight, formatMs, formatUptime, percent, share, statusClass } from "../src/format";

describe("formatMs", () => {
  it("renders sub-10ms values with two decimals", () => {
    expect(formatMs(1.234)).toBe("1.23 ms");
  });
  it("renders tens of milliseconds with one decimal", () => {
    expect(formatMs(42.5)).toBe("42.5 ms");
  });
  it("switches to seconds above one second", () => {
    expect(formatMs(1500)).toBe("1.50 s");
  });
  it("handles invalid values", () => {
    expect(formatMs(Number.NaN)).toBe("—");
    expect(formatMs(-1)).toBe("—");
  });
});

describe("share and percent", () => {
  it("clamps to the unit interval", () => {
    expect(share(5, 10)).toBe(0.5);
    expect(share(20, 10)).toBe(1);
    expect(share(0, 0)).toBe(0);
  });
  it("formats percentages with one decimal", () => {
    expect(percent(1, 3)).toBe("33.3%");
    expect(percent(0, 0)).toBe("0.0%");
  });
});

describe("statusClass", () => {
  it("maps status families", () => {
    expect(statusClass(200)).toBe("status-2xx");
    expect(statusClass("301")).toBe("status-3xx");
    expect(statusClass(429)).toBe("status-4xx");
    expect(statusClass(503)).toBe("status-5xx");
  });
});

describe("clampWeight", () => {
  it("rounds and clamps to 0..100", () => {
    expect(clampWeight(10.4)).toBe(10);
    expect(clampWeight(-5)).toBe(0);
    expect(clampWeight(140)).toBe(100);
    expect(clampWeight(Number.NaN)).toBe(0);
  });
});

describe("breakerTone", () => {
  it("maps breaker states to tones", () => {
    expect(breakerTone("closed")).toBe("ok");
    expect(breakerTone("half-open")).toBe("warn");
    expect(breakerTone("open")).toBe("danger");
  });
});

describe("formatUptime", () => {
  it("renders seconds, minutes, and hours", () => {
    expect(formatUptime(42)).toBe("42s");
    expect(formatUptime(125)).toBe("2m 5s");
    expect(formatUptime(3725)).toBe("1h 2m");
    expect(formatUptime(Number.NaN)).toBe("—");
  });
});
