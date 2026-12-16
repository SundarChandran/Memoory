import { describe, expect, it } from "vitest";

import { splitCitations } from "../components/AskBox.jsx";
import { coverLabel, nextEnding } from "../components/CoverList.jsx";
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

  const product = (end, status = "active", kind = "guarantee") =>
    ({ status, covers: [{ kind, end_date: end }] });

  it("is true until the last day of the guarantee", () => {
    expect(guaranteeActive(product("2026-12-16"), today)).toBe(true);
    expect(guaranteeActive(product("2026-12-15"), today)).toBe(false);
  });

  it("is false without a guarantee, for other covers, or for replaced products", () => {
    expect(guaranteeActive({ status: "active", covers: [] }, today)).toBe(false);
    expect(guaranteeActive(product("2030-01-01", "active", "warranty"), today)).toBe(false);
    expect(guaranteeActive(product("2027-06-01", "replaced"), today)).toBe(false);
  });
});

describe("nextEnding", () => {
  const today = new Date(2026, 11, 16);

  it("picks the running cover that ends soonest within 30 days", () => {
    const covers = [
      { kind: "warranty", name: null, end_date: "2026-12-01" },          // ended
      { kind: "insurance", name: null, end_date: "2026-12-25" },         // 9 days
      { kind: "part", name: "Compressor", end_date: "2026-12-20" },      // 4 days
      { kind: "guarantee", name: null, end_date: "2027-06-01" },         // too far
    ];
    expect(nextEnding(covers, 30, today)).toEqual({ cover: covers[2], days: 4 });
    expect(nextEnding([covers[0], covers[3]], 30, today)).toBeNull();
  });

  it("labels named covers with their kind", () => {
    expect(coverLabel({ kind: "part", name: "Compressor" })).toBe("Compressor (part cover)");
    expect(coverLabel({ kind: "insurance", name: null })).toBe("Insurance");
    expect(coverLabel({ kind: "insurance", name: "Car insurance" })).toBe("Car insurance");
  });
});
