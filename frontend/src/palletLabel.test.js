import test from "node:test";
import assert from "node:assert/strict";
import { palletLabel, palletRange } from "./palletLabel.js";

test("plain labels: just the number, range a-b (default)", () => {
  const r = { label: "plain", width: 4 };
  assert.equal(palletLabel(r, "0832-2534", 30), "30");
  assert.equal(palletRange(r, "0832-2534", 1, 30), "1-30");
});

test("pi labels: PI suffix + padded number, range joined by ~ (same as backend pallet_rule)", () => {
  const r = { label: "pi", width: 4 };
  assert.equal(palletLabel(r, "0832-2534", 30), "2534-0030");
  assert.equal(palletRange(r, "0832-2534", 1, 30), "2534-0001~2534-0030");
  assert.equal(palletLabel({ label: "pi", width: 5 }, "0832-2560", 1001), "2560-01001");
  assert.equal(palletLabel({ label: "pi", width: 2 }, "0832-2534", 123), "2534-123", "never truncated");
});
