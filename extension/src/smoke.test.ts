import { describe, expect, it } from "vitest";

describe("test setup", () => {
  it("has a fake browser document (jsdom)", () => {
    const el = document.createElement("div");
    el.textContent = "hello";
    expect(el.textContent).toBe("hello");
  });
});