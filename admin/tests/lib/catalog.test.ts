import assert from "node:assert/strict";
import test from "node:test";
import { formatPrice } from "../../src/lib/catalog.ts";

test("formats prices with comma grouping and keeps decimal amounts", () => {
  assert.equal(formatPrice(999), "999");
  assert.equal(formatPrice(1000), "1,000");
  assert.equal(formatPrice("1234567.25"), "1,234,567.25");
  assert.equal(formatPrice(null), "—");
});
