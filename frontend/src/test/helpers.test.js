import { describe, expect, it } from "vitest";

import { splitCitations } from "../components/AskBox.jsx";
import { coverLabel, nextEnding } from "../components/CoverList.jsx";
import { cleanFields, hiddenFields } from "../components/ProductForm.jsx";
import { daysUntil, formatDate, guaranteeActive, keyDate } from "../components/ProductCard.jsx";
import { greeting, matchesSearch } from "../components/ProductsPage.jsx";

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

describe("keyDate", () => {
  const today = new Date(2026, 11, 16);
  const cover = (kind, end) => ({ kind, name: null, end_date: end });

  it("shows only the guarantee while it runs", () => {
    const p = { status: "active", covers: [cover("warranty", "2027-06-01"), cover("guarantee", "2027-02-14")] };
    expect(keyDate(p, today)).toEqual({ label: "Guarantee until", date: "2027-02-14", tone: "ok" });
  });

  it("otherwise shows when the last cover ends", () => {
    const p = { status: "active", covers: [cover("warranty", "2026-03-16"), cover("part", "2035-03-16")] };
    expect(keyDate(p, today)).toEqual({ label: "Expires on", date: "2035-03-16", tone: "plain" });
    const old = { status: "warranty_expired", covers: [cover("guarantee", "2026-11-01"), cover("warranty", "2026-08-16")] };
    expect(keyDate(old, today)).toEqual({ label: "Expired on", date: "2026-11-01", tone: "expired" });
  });

  it("handles no covers and replaced products", () => {
    expect(keyDate({ status: "active", covers: [] }, today).date).toBeNull();
    expect(keyDate({ status: "replaced", covers: [], replaced_at: "2026-10-05T10:00:00Z" }, today))
      .toEqual({ label: "Replaced on", date: "2026-10-05", tone: "plain" });
  });
});

describe("greeting", () => {
  it("follows the time of day", () => {
    expect(greeting(new Date(2026, 11, 17, 8))).toBe("Good morning");
    expect(greeting(new Date(2026, 11, 17, 13))).toBe("Good afternoon");
    expect(greeting(new Date(2026, 11, 17, 20))).toBe("Good evening");
  });
});

describe("matchesSearch", () => {
  const tv = { name: "Bravia 55", brand: "Sony", model: "KD-55X80L", store: "Croma" };

  it("matches name, brand, model or store, and everything when empty", () => {
    expect(matchesSearch(tv, "sony")).toBe(true);
    expect(matchesSearch(tv, "x80l")).toBe(true);
    expect(matchesSearch(tv, "croma")).toBe(true);
    expect(matchesSearch(tv, "")).toBe(true);
    expect(matchesSearch(tv, "lg")).toBe(false);
  });

  it("copes with missing fields", () => {
    expect(matchesSearch({ name: "Fan", brand: null }, "havells")).toBe(false);
  });
});

describe("matchesSearch with covers", () => {
  const swift = { name: "Swift VXi", brand: "Maruti", covers: [
    { kind: "insurance", name: "Comprehensive car insurance", provider: "ICICI Lombard", policy_number: "POL-3001" }] };

  it("matches each word anywhere in the product or its covers", () => {
    expect(matchesSearch(swift, "car insurance")).toBe(true);
    expect(matchesSearch(swift, "icici")).toBe(true);
    expect(matchesSearch(swift, "maruti  insurance")).toBe(true);   // extra spaces are fine
    expect(matchesSearch(swift, "swift amc")).toBe(false);          // every word must match
  });
});
