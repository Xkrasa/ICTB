// ═══ 画布纯文档操作（ops_engine.js）═══
// 与后端 canvas_ops.py 语义一致：输入文档返回新文档，失败抛错且不产生部分修改。
(function (root) {
  'use strict';

  function clone(v) { return JSON.parse(JSON.stringify(v)); }
  function err(msg) { var e = new Error(msg); e.name = 'CanvasOpError'; throw e; }

  function validateGraph(nodes, connections) {
    if (!Array.isArray(nodes)) err('nodes 必须是数组');
    if (!Array.isArray(connections)) err('connections 必须是数组');
    var byId = {};
    nodes.forEach(function (n) {
      if (!n || typeof n !== 'object') err('节点必须是对象');
      if (!n.id || typeof n.id !== 'string') err('节点缺少有效 id');
      if (byId[n.id]) err('节点 ID 重复: ' + n.id);
      if (!n.type || typeof n.type !== 'string') err('节点 ' + n.id + ' 缺少 type');
      ['x', 'y'].forEach(function (k) {
        var v = n[k] === undefined ? 0 : n[k];
        if (typeof v !== 'number' || !isFinite(v)) err('节点 ' + n.id + ' 的 ' + k + ' 坐标无效');
      });
      if (n.data !== undefined && (typeof n.data !== 'object' || n.data === null || Array.isArray(n.data))) {
        err('节点 ' + n.id + ' 的 data 必须是对象');
      }
      byId[n.id] = n;
    });
    var ids = {}, links = {};
    connections.forEach(function (c) {
      if (!c || typeof c !== 'object') err('连线必须是对象');
      if (!c.id || typeof c.id !== 'string') err('连线缺少有效 id');
      if (ids[c.id]) err('连线 ID 重复: ' + c.id);
      ids[c.id] = true;
      if (!byId[c.from] || !byId[c.to]) err('连线 ' + c.id + ' 引用了不存在的节点');
      var key = c.from + '->' + c.to;
      if (links[key]) err('重复连线: ' + key);
      links[key] = true;
    });
    return byId;
  }

  function normalize(doc) {
    if (!doc || typeof doc !== 'object') err('画布文档必须是对象');
    var out = clone(doc);
    out.nodes = Array.isArray(out.nodes) ? out.nodes : [];
    out.connections = Array.isArray(out.connections) ? out.connections : [];
    var nodeIds = {};
    out.nodes.forEach(function (n) {
      if (!n || typeof n !== 'object' || !n.id) err('节点缺少有效 id');
      if (!n.type) n.type = 'unknown';
      if (typeof n.x !== 'number') n.x = 0;
      if (typeof n.y !== 'number') n.y = 0;
      if (!n.data || typeof n.data !== 'object') n.data = {};
      nodeIds[n.id] = true;
    });
    var seen = {};
    out.connections = out.connections.filter(function (c) {
      if (!c || typeof c !== 'object') return false;
      if (!c.id) c.id = Math.random().toString(36).slice(2, 12);
      if (!nodeIds[c.from] || !nodeIds[c.to]) return false;
      var key = c.from + '->' + c.to;
      if (seen[key]) return false;
      seen[key] = true;
      return true;
    });
    validateGraph(out.nodes, out.connections);
    return out;
  }

  function applyOps(document, ops) {
    if (!Array.isArray(ops)) err('ops 必须是数组');
    var nodes = clone((document && document.nodes) || []);
    var conns = clone((document && document.connections) || []);
    var byId = {};
    nodes.forEach(function (n) { if (n && n.id) byId[n.id] = n; });

    ops.forEach(function (op, index) {
      if (!op || typeof op !== 'object' || typeof op.type !== 'string') err('ops[' + index + '] 缺少 type');
      var t = op.type;
      if (t === 'set_viewport' || t === 'select_nodes') return;

      if (t === 'add_node') {
        var node = op.node;
        if (!node) {
          node = {};
          Object.keys(op).forEach(function (k) { if (k !== 'type') node[k] = op[k]; });
          if (node.nodeType && !node.type) { node.type = node.nodeType; delete node.nodeType; }
          if (!node.id) node.id = Math.random().toString(36).slice(2, 12);
          if (!node.type) node.type = 'unknown';
          if (node.x === undefined) node.x = 0;
          if (node.y === undefined) node.y = 0;
          if (!node.data) node.data = {};
        }
        if (!node.id) err('ops[' + index + '] add_node 缺少 node.id');
        if (byId[node.id]) err('节点 ID 已存在: ' + node.id);
        if (!node.type) err('ops[' + index + '] add_node 缺少 node.type');
        node = clone(node);
        if (node.x === undefined) node.x = 0;
        if (node.y === undefined) node.y = 0;
        if (!node.data || typeof node.data !== 'object') node.data = {};
        nodes.push(node);
        byId[node.id] = node;

      } else if (t === 'update_node') {
        var nid = op.id;
        if (!byId[nid]) err('节点不存在: ' + nid);
        var target = byId[nid];
        var patch = Object.assign({}, (op.patch && typeof op.patch === 'object') ? op.patch : {});
        ['type', 'x', 'y', 'data'].forEach(function (field) {
          if (op[field] !== undefined) {
            if (field === 'data' && typeof op.data === 'object') patch.data = Object.assign({}, patch.data || {}, op.data);
            else patch[field] = op[field];
          }
        });
        if (patch.type !== undefined) { if (!patch.type) err('节点 type 无效'); target.type = patch.type; }
        ['x', 'y'].forEach(function (k) {
          if (patch[k] !== undefined) {
            if (typeof patch[k] !== 'number' || !isFinite(patch[k])) err('节点 ' + nid + ' 的 ' + k + ' 坐标无效');
            target[k] = patch[k];
          }
        });
        if (patch.data !== undefined) {
          if (typeof patch.data !== 'object' || patch.data === null) err('data 必须是对象');
          target.data = Object.assign({}, target.data || {}, patch.data);
        }

      } else if (t === 'move_nodes') {
        if (!Array.isArray(op.items) || op.items.length === 0) err('move_nodes 缺少 items');
        op.items.forEach(function (item) {
          if (!item || !byId[item.id]) err('move_nodes 节点不存在: ' + (item && item.id));
          var node = byId[item.id];
          var nx = item.x !== undefined ? item.x : node.x + (item.dx || 0);
          var ny = item.y !== undefined ? item.y : node.y + (item.dy || 0);
          if (typeof nx !== 'number' || typeof ny !== 'number') err('move_nodes 坐标无效');
          node.x = nx; node.y = ny;
        });

      } else if (t === 'delete_node') {
        var ids = op.ids || (op.id ? [op.id] : []);
        if (!Array.isArray(ids) || ids.length === 0) err('delete_node 缺少 ids');
        ids.forEach(function (id) { if (!byId[id]) err('节点不存在: ' + id); });
        var remove = {};
        ids.forEach(function (id) { remove[id] = true; delete byId[id]; });
        nodes = nodes.filter(function (n) { return !remove[n.id]; });
        conns = conns.filter(function (c) { return !remove[c.from] && !remove[c.to]; });

      } else if (t === 'delete_connections') {
        if (op.all) { conns = []; }
        else {
          var cids = op.ids || (op.id ? [op.id] : []);
          if (!Array.isArray(cids)) err('delete_connections 缺少 ids 或 all');
          var existing = {};
          conns.forEach(function (c) { existing[c.id] = true; });
          cids.forEach(function (id) { if (!existing[id]) err('连线不存在: ' + id); });
          var rm = {}; cids.forEach(function (id) { rm[id] = true; });
          conns = conns.filter(function (c) { return !rm[c.id]; });
        }

      } else if (t === 'connect_nodes') {
        var edge = op.connection;
        if (!edge) edge = { id: op.id, from: op.from, to: op.to, fromField: op.fromField, toField: op.toField };
        if (!edge || !byId[edge.from] || !byId[edge.to]) err('connect_nodes 节点不存在');
        if (edge.from === edge.to) err('不允许节点自连');
        var existingEdge = conns.find(function (c) { return c.from === edge.from && c.to === edge.to; });
        if (existingEdge) {
          if (edge.fromField) existingEdge.fromField = edge.fromField;
          if (edge.toField) existingEdge.toField = edge.toField;
          return;
        }
        var cid = edge.id || Math.random().toString(36).slice(2, 12);
        if (conns.some(function (c) { return c.id === cid; })) err('连线 ID 已存在: ' + cid);
        var conn = { id: cid, from: edge.from, to: edge.to };
        if (edge.fromField) conn.fromField = edge.fromField;
        if (edge.toField) conn.toField = edge.toField;
        conns.push(conn);

      } else if (t === 'replace_graph') {
        var graph = op.graph;
        if (!graph || !Array.isArray(graph.nodes)) err('replace_graph 缺少 graph.nodes');
        var norm = normalize({ nodes: graph.nodes, connections: graph.connections || [] });
        nodes = norm.nodes; conns = norm.connections;
        byId = {};
        nodes.forEach(function (n) { byId[n.id] = n; });

      } else {
        err('未知操作类型: ' + t);
      }
    });

    validateGraph(nodes, conns);
    var result = clone(document || {});
    result.nodes = nodes;
    result.connections = conns;
    return result;
  }

  var api = {
    applyOps: applyOps,
    normalize: normalize,
    validateGraph: validateGraph,
  };
  if (root) root.CanvasOpsEngine = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : (typeof globalThis !== 'undefined' ? globalThis : this));
