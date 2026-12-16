import test from "node:test";
import assert from "node:assert/strict";
import { boxLabel, boxRange } from "./boxLabel.js";

test("plain labels: just the number, range a-b (demo default)", () => {
  const r = { label: "plain", width: 4 };
  assert.equal(boxLabel(r, "0832-2534", 30), "30");
  assert.equal(boxRange(r, "0832-2534", 1, 30), "1-30");
});

test("pi labels: PI suffix + padded number, range joined by ~ (same as backend box_rule)", () => {
  const r = { label: "pi", width: 4 };
  assert.equal(boxLabel(r, "0832-2534", 30), "2534-0030");
  assert.equal(boxRange(r, "0832-2534", 1, 30), "2534-0001~2534-0030");
  assert.equal(boxLabel({ label: "pi", width: 5 }, "0832-2560", 1001), "2560-01001");
  assert.equal(boxLabel({ label: "pi", width: 2 }, "0832-2534", 123), "2534-123", "never truncated");
});
