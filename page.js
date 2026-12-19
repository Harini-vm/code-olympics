const byId = id => document.getElementById(id);
const data = JSON.parse(byId("recording").textContent);
const stepAt = number => data.steps[number - data.oldest]; // undefined if unknown or too old
const WHY = {
  set: "This line set it.",
  argument: "This call passed it in, or left it at its default.",
  unclear: "This call passed it in, but from which part of the line is not certain.",
  changed: "It changed, or may have been set, while this line ran.",
  returned: "The function gave it back here.",
  ended: "The function ended here without a return, so Python gave back None.",
};

// Uses textContent and never innerHTML, because the script's own text may contain HTML.
const make = (tag, textContent, onclick) => Object.assign(document.createElement(tag), { textContent, onclick });
const valueButton = item => make("button", `${item.name} = ${item.value}`, () => showChain(item));

/** The variables of a step as it starts, plus "name() at step 5" for the result of each call that it made. */
const valuesOf = step => Object.entries(step.vars).map(([name, index]) =>
  ({ name, word: name.split(" ")[0], ...data.variables[index] }));

/** One link of the chain: the step a value came from, what went into it, and which to follow by itself. */
function explain(item, canFollow = true) {
  const source = stepAt(item.origin);
  if (!source) return { why: "It was set outside the part that Backstory recorded. The trail ends here.", inputs: [] };
  // If the origin of `item.price` is not known, `item` is the input.
  const reads = (item.reads || source.reads).map(name => name in source.vars ? name : name.split(".")[0]);
  // A crash or a change in `item.price = 5` depends on `item`, but the new price does not.
  if (!item.how || item.how === "changed") reads.push(item.name, ...source.objects);
  // Without its own list, a value also depends on calls that the line hides, as in a property.
  const inputs = valuesOf(source).filter(({ word }) => reads.includes(word) || !item.reads && word.endsWith("()"));
  const direct = inputs.filter(({ word, value }) => word === source.direct && value === item.value);
  // Follow only when there is no choice to make. A change in place does not show what caused it, and an
  // unclear argument could even be followed to the result of its own call, round and round.
  // `direct` is null if several statements share the line, because any of them can have read the inputs.
  const follow = canFollow && source.direct !== null && !["changed", "unclear"].includes(item.how);
  const next = follow && [direct, inputs].find(list => list.length === 1)?.[0];
  const ending = inputs.length ? " Does one of these look wrong? Click it:" : " The trail ends here.";
  return { source, why: WHY[item.how] + (next ? "" : ending), inputs, next };
}

function showChain(item) {
  byId("chain").replaceChildren();
  for (const line of byId("code").children) line.dataset.links = "";
  // Stops after 25 links, because the chain of an endless recursion would fill the page.
  for (let number = 1; item; number++) {
    const { source, why, inputs, next } = explain(item, number < 25), { origin } = item, row = make("li", "");
    row.append(make("strong", `${item.name} = ${item.value}`), make("div", why));
    if (source) row.append(make("button", `${source.line}: ${data.lines[source.line - 1]}`, () => show(origin)));
    row.append(...inputs.filter(input => input !== next).map(valueButton));
    byId("chain").append(row);
    // Marks the line in the code with the number of this link.
    if (source) byId("code").children[source.line - 1].dataset.links += ` ${number}`;
    item = next;
  }
}

function show(number) {
  // The only step of an empty script has line 0, so show the first row then.
  const step = stepAt(number), rows = byId("code").children, line = rows[step.line - 1] || rows[0];
  slider.value = number;
  for (const row of rows) row.className = row === line ? "now" : "";
  byId("code").scrollTop = line.offsetTop - byId("code").clientHeight / 2;
  byId("place").textContent = `Step ${number + 1}: line ${step.line} in ${step.name}`;
  byId("values").replaceChildren(...valuesOf(step).map(valueButton));
}

byId("headline").textContent = data.headline;
byId("code").append(...data.lines.map((line, index) => make("div", `${index + 1}`.padStart(4) + `  ${line}  `)));
const slider = Object.assign(byId("slider"), { min: data.oldest, max: data.oldest + data.steps.length - 1 });
// Long cleanup code can push the crash out of the recording. Then show the oldest step that is left.
show(Math.max(data.start, data.oldest));
const used = explain({ origin: data.start }).inputs;
// Most surprises in Python are a None, alone or inside another value. This only picks where to start.
showChain(used.find(item => item.value === "None") || used.find(item => item.value.includes("None")) || used[0]);
