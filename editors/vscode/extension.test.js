"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const test = require("node:test");
const {reviewArgs} = require("./extension");

test("active files are a single literal argument and cannot escape the workspace", () => {
  const root = path.resolve("store");
  const file = "-orders $state; example.py";
  assert.deepEqual(reviewArgs(root,path.join(root,file)), [
    "review", "--workspace", root, "--mode", "compare", "--explain", "--file=" + file
  ]);
  assert.throws(() => reviewArgs(root,path.resolve("store-other",file)));
});

test("staged command has no file override", () => {
  assert.deepEqual(reviewArgs("/shop",null), [
    "review", "--workspace", "/shop", "--mode", "compare", "--explain", "--staged"
  ]);
});
