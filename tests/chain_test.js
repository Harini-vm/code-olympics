// Runs the real page.js from a finished page against a tiny fake DOM, then prints the chain it drew.
const fs = require("fs"), vm = require("vm");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.dataset = {}; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
}
const page = fs.readFileSync(process.argv[2], "utf8"), ids = {};
const [, recording, code] = page.match(/id="recording">(.*?)<\/script>\s*<script>(.*)<\/script>/s);
const document = { createElement: tag => new Node(tag),
  getElementById: id => ids[id] ??= Object.assign(new Node(id), id === "recording" ? { textContent: recording } : {}) };
vm.runInNewContext(code, { document });
const buttons = ids.values.children, wanted = process.argv[3];
if (wanted) buttons.find(button => button.textContent.startsWith(wanted + " = ")).onclick();
console.log(JSON.stringify(ids.chain.children.map(row => {
  const [value, why, ...rest] = row.children.map(node => node.textContent.replace(/^(\d+: )\s+/, "$1"));
  return { value, why, rest };
})));
