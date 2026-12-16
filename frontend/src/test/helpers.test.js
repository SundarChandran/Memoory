import { describe, expect, it } from "vitest";

import { splitCitations } from "../components/AskBox.jsx";
import { cleanFields, hiddenFields } from "../components/ProductForm.jsx";
import { daysUntil, formatDate, guaranteeActive } from "../components/ProductCard.jsx";

describe("daysUntil", () => {
  const today = new Date(2026, 11, 15); // 15 Dec 2026, local time

  it("counts whole days ahead, behind and today", () => {
    expect(daysUntil("2026-12-15", today)).toBe(0);
    expect(daysUntil("2027-01-14", today)).toBe(30);
    expect(daysUntil("2026-12-14", today)).toBe(-1);
  });
});

describe("formatDate", () => {
  it("shows a dash for unknown dates", () => {
    expect(formatDate(null)).toBe("—");
  });

  it("formats an ISO date without shifting the day", () => {
    expect(formatDate("2027-01-31")).toContain("31");
  });
});

describe("cleanFields", () => {
  it("drops empty and blank values and trims the rest", () => {
    expect(cleanFields({ name: " TV ", store: "", cost: "  " })).toEqual({ name: "TV" });
  });
});

describe("hiddenFields", () => {
  it("keeps extracted values that have no input in the form", () => {
    expect(hiddenFields({ name: "TV", serial_number: "SN1", discount: "500" }))
      .toEqual({ serial_number: "SN1", discount: "500" });
  });
});

describe("splitCitations", () => {
  it("turns [S1] markers into citation parts", () => {
    expect(splitCitations("Covered [S1] until 2028 [S2].")).toEqual(
      ["Covered ", { cite: "S1" }, " until 2028 ", { cite: "S2" }, "."]);
  });
});

describe("guaranteeActive", () => {
  const today = new Date(2026, 11, 16);

  it("is true until the last day of the guarantee", () => {
    expect(guaranteeActive({ guarantee_end_date: "2026-12-16", status: "active" }, today)).toBe(true);
    expect(guaranteeActive({ guarantee_end_date: "2026-12-15", status: "active" }, today)).toBe(false);
  });

  it("is false without a guarantee or for replaced products", () => {
    expect(guaranteeActive({ guarantee_end_date: null, status: "active" }, today)).toBe(false);
    expect(guaranteeActive({ guarantee_end_date: "2027-06-01", status: "replaced" }, today)).toBe(false);
  });
});
