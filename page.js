const byId = id => document.getElementById(id);
const data = JSON.parse(byId("recording").textContent);
const oldest = data.steps[0].number;
const stepAt = number => data.steps[number - oldest]; // undefined when the step is unknown or too old
const WHY = {
  set: "This line set it.",
  argument: "This call passed it in, or left it at its default.",
  unclear: "This call passed it in, but from which part of the line is not certain.",
  changed: "It changed while this line ran.",
  returned: "The function gave it back here.",
  ended: "The function ended here without a return, so Python gave back None.",
};

// Uses textContent and never innerHTML, because the script's own text may contain HTML.
const add = (parent, tag, textContent, onclick) =>
  Object.assign(parent.appendChild(document.createElement(tag)), { textContent, onclick });

const addValue = (parent, item) => add(parent, "button", `${item.name} = ${item.value}`, () => showChain(item));

/** The variables of a step as it starts, plus "name()" for the result of each call that its line made. */
const valuesOf = step => Object.entries(step.vars).map(([name, state]) => ({ name, ...data.states[state] }));

/** One link of the chain: the step a value came from, what went into it, and which of those to follow. */
function explain(item) {
  const source = stepAt(item.origin);
  if (!source) return { why: "It was set outside the part that Backstory recorded.", inputs: [] };
  // Without its own list, a value depends on all that its line read or called, even calls hidden in a property.
  const isInput = word => item.reads ? item.reads.includes(word) : source.reads.includes(word) || word.endsWith("()");
  const inputs = valuesOf(source).filter(input => isInput(input.name.split(" ")[0]));
  const direct = inputs.filter(input => input.name.split(" ")[0] === source.direct && input.value === item.value);
  // Follow only when there is no choice to make. A change in place does not show what caused it.
  const next = item.how !== "changed" && [direct, inputs].find(list => list.length === 1)?.[0];
  return { source, why: WHY[item.how], inputs, next };
}

function showChain(item) {
  byId("chain").replaceChildren();
  while (item) {
    const { source, why, inputs, next } = explain(item), row = add(byId("chain"), "li", "");
    add(row, "strong", `${item.name} = ${item.value}`);
    add(row, "div", why + (next ? "" : inputs.length ? " Pick a value to go on:" : " The trail ends here."));
    if (source) add(row, "button", `${source.line}: ${data.lines[source.line - 1].trim()}`, () => show(source.number - oldest));
    inputs.filter(input => input !== next).forEach(input => addValue(row, input));
    item = next;
  }
}

function show(index) {
  // The only step of an empty script has line 0, so show the first row then.
  const step = data.steps[index], rows = byId("code").children, line = rows[step.line - 1] || rows[0];
  byId("slider").value = index;
  for (const row of rows) row.className = row === line ? "now" : "";
  byId("code").scrollTop = line.offsetTop - byId("code").clientHeight / 2;
  byId("place").textContent = `Step ${step.number + 1}: ${step.kind} in ${step.name}, line ${step.line}`;
  byId("values").replaceChildren();
  valuesOf(step).forEach(item => addValue(byId("values"), item));
}

byId("headline").textContent = data.headline;
data.lines.forEach((line, index) => add(byId("code"), "div", `${String(index + 1).padStart(4)}  ${line}`));
Object.assign(byId("slider"), { max: data.steps.length - 1, oninput: event => show(+event.target.value) });
// Long cleanup code can push the crash out of the recording. Then show the oldest step that is left.
show(Math.max(data.start - oldest, 0));
const used = explain({ origin: data.start }).inputs;
showChain(used.find(item => item.value === "None") || used[0]);
