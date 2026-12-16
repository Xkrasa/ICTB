import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ops = require("../../static/js/ops_engine.js");

const baseDoc = () => ({
  id: "c1",
  name: "test",
  nodes: [
    { id: "img", type: "image_input", x: 100, y: 100, data: { image_url: "/assets/a.png" } },
    { id: "gen", type: "gpt_image", x: 400, y: 100, data: { prompt: "cat" } },
  ],
  connections: [{ id: "c1", from: "img", to: "gen" }],
});

test("add/update/delete nodes keeps document immutable", () => {
  const doc = baseDoc();
  const before = JSON.stringify(doc);
  const next = ops.applyOps(doc, [
    { type: "add_node", node: { id: "video", type: "seedance_video", x: 700, y: 100, data: {} } },
    { type: "update_node", id: "gen", patch: { data: { prompt: "dog" } } },
    { type: "connect_nodes", connection: { from: "gen", to: "video" } },
  ]);
  assert.equal(JSON.stringify(doc), before);
  assert.equal(next.nodes.length, 3);
  assert.equal(next.nodes.find(n => n.id === "gen").data.prompt, "dog");
  assert.equal(next.connections.length, 2);
  assert.ok(next.connections.find(c => c.from === "gen" && c.to === "video").id);
});

test("duplicate node id or dangling connection throws atomically", () => {
  const doc = baseDoc();
  assert.throws(() => ops.applyOps(doc, [
    { type: "delete_node", ids: ["gen"] },
    { type: "add_node", node: { id: "img", type: "image_input", data: {} } },
  ]), /已存在/);
  assert.throws(() => ops.applyOps(doc, [
    { type: "connect_nodes", connection: { from: "img", to: "nope" } },
  ]), /不存在/);
  // 原文档不受影响
  assert.equal(doc.nodes.length, 2);
  assert.equal(doc.connections.length, 1);
});

test("delete_node removes attached connections", () => {
  const next = ops.applyOps(baseDoc(), [{ type: "delete_node", ids: ["gen"] }]);
  assert.deepEqual(next.nodes.map(n => n.id), ["img"]);
  assert.equal(next.connections.length, 0);
});

test("duplicate connect_nodes is idempotent and can update ports", () => {
  const next = ops.applyOps(baseDoc(), [
    { type: "connect_nodes", connection: { from: "img", to: "gen", toField: "image1" } },
  ]);
  assert.equal(next.connections.length, 1);
  assert.equal(next.connections[0].toField, "image1");
});

test("move_nodes supports absolute and delta coordinates", () => {
  const next = ops.applyOps(baseDoc(), [
    { type: "move_nodes", items: [{ id: "img", dx: 10, dy: -5 }, { id: "gen", x: 500, y: 200 }] },
  ]);
  const img = next.nodes.find(n => n.id === "img");
  const gen = next.nodes.find(n => n.id === "gen");
  assert.equal(img.x, 110);
  assert.equal(img.y, 95);
  assert.equal(gen.x, 500);
  assert.equal(gen.y, 200);
});

test("replace_graph and normalize drops dangling connections", () => {
  const next = ops.applyOps(baseDoc(), [
    { type: "replace_graph", graph: {
      nodes: [{ id: "a", type: "image_input", x: 1, y: 2, data: {} }],
      connections: [{ id: "bad", from: "a", to: "missing" }],
    } },
  ]);
  assert.equal(next.nodes.length, 1);
  assert.equal(next.connections.length, 0);
  const norm = ops.normalize({ nodes: [{ id: "a", type: "image_input" }], connections: [{ from: "a", to: "a" }] });
  assert.equal(norm.nodes[0].data && Object.keys(norm.nodes[0].data).length, 0);
});
