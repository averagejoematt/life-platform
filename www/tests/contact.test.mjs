// The privacy policy's contact route: nothing until a click, then one working mail link.
import assert from "node:assert/strict";
import { test } from "node:test";

import { address, mount } from "../src/islands/contact.js";

test("the link appears only after a click, with the assembled address", () => {
  const made = [];
  const doc = {
    querySelectorAll: () => [button],
    createElement: (tag) => {
      const el = { tag, focus() { this.focused = true; } };
      made.push(el);
      return el;
    },
  };
  const button = { on: {}, addEventListener(type, fn) { this.on[type] = fn; }, replaceWith(el) { this.replacedBy = el; } };
  mount(doc);
  assert.equal(made.length, 0);
  button.on.click();
  const link = button.replacedBy;
  assert.equal(link.tag, "a");
  assert.match(address(), /^[a-z]+\u{40}averagejoematt\.com$/u);
  assert.equal(link.href, `${"mail"}to:${address()}`);
  assert.equal(link.textContent, address());
  assert.ok(link.focused);
});
