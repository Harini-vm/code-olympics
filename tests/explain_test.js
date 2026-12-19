// Prints every answer that the pages in a folder can show: one line per page, with the real explain() of page.js.
const fs = require("fs"), vm = require("vm");
const rows = Array(999).fill({ dataset: {} });
const node = extra => ({ append() {}, replaceChildren() {}, dataset: {}, children: rows, ...extra });
const folder = process.argv[2];
for (const file of fs.readdirSync(folder).filter(name => name.endsWith(".html"))) {
  const page = fs.readFileSync(`${folder}/${file}`, "utf8"), ids = {};
  const [, recording, code] = page.match(/id="recording">(.*?)<\/script>\s*<script>(.*)<\/script>/s);
  const document = { createElement: () => node(), getElementById: id => ids[id] ??= node({ textContent: recording }) };
  const context = vm.createContext({ document });
  // The page opens with a chain. It is left out here, because each chain is followed below, with a limit.
  vm.runInContext(code.replace(/showChain\(used.*/, ""), context);
  const answers = vm.runInContext(`data.steps.map(step => ({ line: step.line, items: valuesOf(step).map(item => {
    const { source, inputs, next } = explain(item);
    let links = 0;
    for (let link = next; link && links < 1000; link = explain(link).next) links += 1;
    return { name: item.name, how: item.how, origin: item.origin, inputs: inputs.map(input => input.word),
      next: next ? next.word : null, direct: source ? source.direct : "", endless: links === 1000 };
  }) }))`, context);
  console.log(JSON.stringify([file, answers]));
}
