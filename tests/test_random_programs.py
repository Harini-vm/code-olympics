"""Checks the claim "it does not guess" on random programs.

Each program exists twice: the plain script, which Backstory records, and a copy with `T.` calls in it. The copy writes
down the truth while it runs: which step set each variable, and what that step read. Then every answer that the page can
give, for every value at every step, is compared with the truth. The values are few and small on purpose, so different
variables are often equal by coincidence.

Run 5,000 other programs with: python tests/test_random_programs.py 5000 SEED
"""
import json
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NODE = shutil.which("node")
PREAMBLE = "class A:\n    x = 7\n"
NAMES = {"a", "b", "c", "s", "o", "o2", "p", "q", "u", "v", "e"}


class Generator:
    """Writes one random program, in both versions, line by line."""

    def __init__(self, seed):
        self.random = random.Random(seed)
        self.plain, self.noted = PREAMBLE.splitlines(), PREAMBLE.splitlines()
        self.depth, self.callable, self.parameters = 0, [], {}
        self.loops = {}  # the variable of a comprehension, and the variables that it loops over
        for name in "fg":
            self.function(name)
        self.first = len(self.plain) + 1
        self.names, self.shared = ["a", "b", "c", "s", "o", "o2"], set()
        for name, value in zip(self.names, ("1", "None", "0", "[1]", "A()", "A()")):
            self.assign(name, value)
        for _ in range(self.random.randint(6, 16)):
            if self.random.random() < 0.75:
                self.attempt()
            else:
                self.statement()

    def add(self, plain, *noted):
        self.plain.append("    " * self.depth + plain)
        self.noted.extend("    " * self.depth + line for line in noted)

    @property
    def step(self):
        return f"T.step({len(self.plain) + 1}, locals())"

    def write(self, name, reads):
        return f"T.write({name!r}, {sorted(reads)}, {name in self.shared})"

    def function(self, name):
        self.parameters[name] = self.random.choice([("p",), ("p", "q")])
        self.names = [*self.parameters[name], *self.random.sample(["a", "b", "o", "s", "u", "v"], 4)]
        local = {"u", "v", *self.parameters[name]}
        self.shared = set(self.names) - local
        default = self.random.choice(["", "=None", "=1"])
        self.add(f"def {name}({', '.join(part + default for part in self.parameters[name])}):",
                 f"def {name}({', '.join(part + default for part in self.parameters[name])}):")
        self.depth += 1
        if self.shared:
            self.add(f"global {', '.join(sorted(self.shared))}", f"global {', '.join(sorted(self.shared))}")
        self.block(self.random.randint(1, 4))
        if self.random.random() < 0.7:
            self.give_back()
        self.depth -= 1
        self.callable.append(name)

    def give_back(self):
        text, noted, reads = self.expression()
        self.add(f"return {text}", self.step, f"return T.give({noted}, {sorted(reads)})")

    def name(self):
        return self.random.choice(self.names)

    def atom(self):
        """One value as (plain text, noted text, what it reads)."""
        choice = self.random.random()
        if choice < 0.2:
            text = self.random.choice(["None", "0", "1", "[]", "[1]"])
            return text, text, set()
        if choice < 0.35:
            text = self.random.choice(["o", "o2", "p"] if "p" in self.names else ["o", "o2"]) + ".x"
            item = text.split(".")[0]
            return text, text, self.loops.get(item, {text})
        if choice < 0.5 and self.callable:
            return self.call()
        name = self.random.choice([self.name(), *self.loops])
        return name, name, self.loops.get(name, {name})

    def call(self):
        function = self.random.choice(self.callable)
        # In a comprehension, an argument can mix the loop variable with others.
        parts = [self.expression() if self.loops else self.atom() for _ in self.parameters[function]]
        parts = parts[:self.random.choice([1, 2, 2])]
        style = self.random.choice(["plain", "plain", "keyword", "star"])
        names = self.parameters[function]
        texts = [[part[index] for part in parts] for index in (0, 1)]
        if style == "keyword":
            texts = [[f"{name}={text}" for name, text in zip(names, column)] for column in texts]
        if style == "star":
            texts = [[f"*[{', '.join(column)}]"] for column in texts]
        reads = {name: sorted(part[2]) for name, part in zip(names, parts)}
        return (f"{function}({', '.join(texts[0])})", f"T.call({function}, {reads}, {', '.join(texts[1])})",
                {f"{function}()"}.union(*(part[2] for part in parts)))

    def expression(self):
        first, second, third = self.atom(), self.atom(), self.atom()
        shape = self.random.choice(
            ["{0}", "{0}", "{0}", "{0} + {1}", "{0} or {1}", "{0} if {2} else {1}", "[{0}, {1}]"])
        used = [part for index, part in enumerate((first, second, third)) if f"{{{index}}}" in shape]
        texts = [shape.format(*(part[index] for part in (first, second, third))) for index in (0, 1)]
        return *texts, set().union(*(part[2] for part in used))

    def assign(self, name, text, noted=None, reads=()):
        self.add(f"{name} = {text}", self.step, f"{name} = {noted or text}", self.write(name, reads))

    def block(self, size):
        for _ in range(size):
            self.statement()

    def statement(self):
        name, other = self.name(), self.name()
        text, noted, reads = self.expression()
        item = self.random.choice(["o", "o2", "p"] if "p" in self.names else ["o", "o2"])
        kind = self.random.choice(["assign"] * 5 + ["attribute"] * 2 + [
            "more", "swap", "twice", "both", "setattr", "append", "comprehension", "for", "if", "if", "try", "call",
            "alias", "new", "delete", "more attribute", "tuple attribute", "both attribute",
            "call in comprehension", "call in comprehension"])
        if kind in ("for", "if", "try") and self.depth > 2 or kind == "call in comprehension" and not self.callable:
            kind = "assign"
        if kind == "assign":
            self.assign(name, text, noted, reads)
        elif kind == "attribute":
            self.add(f"{item}.x = {text}", self.step, f"{item}.x = {noted}", f"T.set({item}, {sorted(reads)})")
        elif kind == "more attribute":
            self.add(f"{item}.x += {text}", self.step, f"T.keep({item})", f"{item}.x += {noted}",
                     f"T.set(T.kept(), {sorted(reads | {item + '.x'})})")
        elif kind == "tuple attribute":
            self.add(f"{item}.x, {name} = {name}, {item}.x", self.step, f"T.keep({item})",
                     f"{item}.x, {name} = {name}, {item}.x",
                     f"T.set(T.kept(), {None if name == item else [name, item + '.x']})",
                     self.write(name, [name, item + ".x"]))
        elif kind == "more":
            self.add(f"{name} += {text}", self.step, f"{name} += {noted}", self.write(name, reads | {name}))
        elif kind == "swap":
            self.add(f"{name}, {other} = {other}, {name}", self.step, f"{name}, {other} = {other}, {name}",
                     self.write(name, [name, other]), self.write(other, [name, other]))
        elif kind == "twice":
            self.add(f"{name} = {other} = {text}", self.step, f"{name} = {other} = {noted}",
                     self.write(name, reads), self.write(other, reads))
        elif kind == "both":
            self.add(f"{name} = {text}; {other} = {name}", self.step, f"{name} = {noted}", self.write(name, reads),
                     f"{other} = {name}", self.write(other, {name}))
        elif kind == "both attribute":
            self.add(f"{item}.x = {text}; {name} = 0", self.step, f"{item}.x = {noted}",
                     # With `o.x = value; o = 0`, the object has lost its name when the line is done: a known limit.
                     f"T.set({item}, {None if name == item else sorted(reads)})", f"{name} = 0", self.write(name, ()))
        elif kind == "setattr":
            self.add(f"setattr({item}, 'x', {text})",
                     self.step, f"T.keep({item})", f"setattr({item}, 'x', {noted})", "T.set(T.kept(), None)")
        elif kind == "append":
            self.add(f"{name}.append({text})", self.step, f"{name}.append({noted})")
        elif kind == "comprehension":
            # The README names one limit here: a global that shares its name with a loop in the same function.
            other = self.random.choice(sorted(set(self.names) - self.shared))
            self.assign(name, f"[{other} for {other} in {name}]", None, {name})
        elif kind == "call in comprehension":
            # A value of the loop variable comes from the list that the loop goes over.
            other = self.random.choice(sorted(set(self.names) - self.shared))
            items = [name, self.random.choice([name, self.name()])]
            self.loops = {other: set(items)}
            text, noted, reads = self.call()
            self.loops = {}
            loop = f"for {other} in [{', '.join(items)}]"
            self.assign(name, f"[{text} {loop}]", f"[{noted} {loop}]", reads | set(items))
        elif kind == "call":
            text, noted, _ = self.call() if self.callable else (text, noted, reads)
            self.add(text, self.step, noted)
        elif kind == "alias":
            self.assign(item if item in self.names else name, name, None, {name})
        elif kind == "new":
            self.assign(name, "A()")
        elif kind == "delete":
            self.add(f"del {name}", self.step, f"del {name}", f"T.delete({name!r}, {name in self.shared})")
        elif kind == "for":
            source = self.random.choice(["range(2)", "[None, 1]", "[]", f"{name}[:2]"])  # a copy, so every loop ends
            line, reads = len(self.plain) + 1, [name] if source.startswith(f"{name}[") else []
            self.nested(f"for {other} in {source}:",
                        f"for {other} in T.loop({line}, lambda: {source}, {other!r}, {reads}, {other in self.shared}):")
        elif kind == "if":
            self.nested(f"if {name}:", f"if {self.step} or {name}:")
        elif kind == "try":
            self.attempt()

    def attempt(self):
        self.add("try:", self.step, "try:")
        self.inside()
        self.add("except Exception:", "except Exception:", f"    {self.step}")
        self.inside()

    def nested(self, plain, noted):
        self.add(plain, noted)
        self.inside()

    def inside(self):
        self.depth += 1
        self.block(self.random.randint(1, 2))
        if self.parameters and self.callable != ["f", "g"] and self.random.random() < 0.2:
            self.give_back()
        else:
            self.assign(self.name(), "0")
        self.depth -= 1


def freeze(value, level=0):
    """The content of a value, as deep as describe.py shows it: at the last level only the size."""
    if type(value).__name__ == "A":
        return "A", list(vars(value)), freeze(list(vars(value).values()), level)
    if isinstance(value, list):
        return [freeze(part, level + 1) for part in value] if level < 3 else len(value)
    return repr(value)


class Truth:
    """The `T` of the noted copy. Its steps are numbered from 0 at the first line after the functions."""

    def __init__(self):
        self.steps, self.frames, self.objects, self.alive = [], [{}], {}, []
        self.reads, self.results, self.parameters = {}, {}, {}

    def step(self, line, variables):
        self.frames[-1]["step"] = len(self.steps)
        names = {name: value for name, value in {**self.module, **variables}.items() if name in NAMES}
        self.alive.append(names)
        writers = {**self.frames[0], **self.frames[-1]}
        self.steps.append(dict(number=len(self.steps), line=line, writers=writers,
                               arguments=self.frames[-1].get("arguments"), owner=id(self.frames[-1]),
                               objects=dict(self.objects),
                               ids={name: id(value) for name, value in names.items()},
                               content={name: freeze(value) for name, value in names.items()}))

    def now(self):
        return self.frames[-1]["step"]

    def write(self, name, reads, shared, step=None):
        self.frames[0 if shared else -1][name] = self.now()
        self.reads[self.now(), name] = reads

    def delete(self, name, shared):
        self.frames[0 if shared else -1].pop(name, None)

    def keep(self, item):
        """Remember the object for later in this line, where its variable can be gone already."""
        self.frames[-1]["kept"] = item

    def kept(self):
        return self.frames[-1]["kept"]

    def set(self, item, reads):
        self.alive.append(item)
        self.objects[id(item)] = None if reads is None else self.now()
        self.reads[self.now(), id(item)] = reads

    def loop(self, line, source, name, reads, shared):
        values = None
        while True:
            self.step(line, sys._getframe(1).f_locals)  # those of the code that runs the loop
            values = iter(source()) if values is None else values
            try:
                value = next(values)
            except StopIteration:
                return
            self.write(name, reads, shared)
            yield value

    def give(self, value, reads):
        self.frames[-1]["return"] = self.now(), reads
        return value

    def call(self, function, reads, *values, **named):
        caller = self.now()
        names = function.__code__.co_varnames[:function.__code__.co_argcount]
        frame = {name: caller for name in names}
        self.frames.append(frame)
        self.alive.append(frame)
        frame["arguments"] = reads
        try:
            result = function(*values, **named)
            step, read = frame.get("return", (frame.get("step", len(self.steps)), None))
            self.step(None, {})
        finally:
            self.frames.pop()
        self.results[caller, function.__name__, step] = read
        return result


class Comparison:
    """Compares each answer of one page with the truth, and collects the false ones."""

    def __init__(self, truth, page, first, source):
        self.truth, self.page, self.source = truth, page, source
        self.false, self.counts, self.notes = [], Counter(), Counter()
        self.offset = next(number for number, step in enumerate(page) if step["line"] == first)
        pairs = list(enumerate(zip(truth.steps, page[self.offset:])))
        # The copy cannot know about a repeated line. From there on the steps have other numbers.
        repeated = next((index for index, (real, step) in pairs if real["line"] not in (None, step["line"])
                         and self.is_repeated(index, step["line"])), None)
        if repeated is not None:
            self.notes["programs compared only in part"] += 1
        for index, (real, step) in pairs[:repeated]:
            if real["line"] not in (None, step["line"]):
                self.false.append((index, "the noted copy ran differently", real["line"], step["line"]))
                return
            for item in step["items"] if real["line"] else []:
                # The result of a call is already listed at the step that made the call.
                if repeated is not None and item["origin"] - self.offset >= repeated:
                    continue
                problem = self.check(index, real, **item)
                kind = item["how"] if item["origin"] >= 0 else "unknown"
                self.counts[kind, bool(item["next"])] += 1
                if problem:
                    self.false.append((index + self.offset + 1, step["line"], item, problem))

    def is_repeated(self, index, line):
        """Python can report a line with two statements twice, such as `x = a if b else c; y = 0`."""
        # The line can also belong to a function that fails there, so this looks at the last line of each call.
        last_lines = {step["owner"]: step["line"] for step in self.truth.steps[:index] if step["line"]}
        return line in last_lines.values() and "; " in self.source[line - 1]

    def check(self, index, real, name, how, origin, inputs, next, direct, endless):
        """Return what is false about one answer, or None."""
        if endless:
            return "the chain never ends"
        origin -= self.offset
        if "() at step" in name:
            function, number = name.split("() at step ")
            key = index, function, int(number) - 1 - self.offset
            if key not in self.truth.results:
                return "no such call"
            reads = self.truth.results[key]
            if how == "ended":
                return "it did return" if reads is not None else None
            if reads is None:
                return "it did not return"
            return self.check_inputs(key[2], reads, inputs, next, direct)
        if origin < 0:
            return None  # "It was set outside the part that Backstory recorded" claims nothing here.
        if name.endswith(".x"):
            owner = real["ids"][name[:-2]]
            if owner in real["objects"] and real["objects"][owner] is None:
                self.notes["set again to an equal value in a hidden way (a known limit)"] += 1
                return None
            if real["objects"].get(owner) != origin:
                return f"set at {real['objects'].get(owner)}, not {origin}"
            return how == "set" and self.check_inputs(origin, self.truth.reads[origin, owner], inputs, next, direct)
        writer = real["writers"].get(name)
        if how == "changed":
            before = self.truth.steps[origin]
            after = self.following(origin, before)
            # A function that the line called can also set the variable, even to an equal value.
            set_meanwhile = writer is not None and origin <= writer < after["number"]
            # It can also change there and then change back, so every step in between counts.
            same_object = [step["content"][name] for step in self.truth.steps[origin:after["number"]]
                           if name in step["ids"] and step["ids"][name] == before["ids"].get(name)]
            versions = [*same_object, after["content"].get(name)]
            if all(version == before["content"].get(name) for version in versions) and not set_meanwhile:
                return "it did not change there"
            return self.check_content(name, after, real)
        if writer != origin:
            return f"set at {writer}, not {origin}"
        if how == "set":
            since = self.following(origin, self.truth.steps[origin])
            return (self.check_content(name, since, real)
                    or self.check_inputs(origin, self.truth.reads[origin, name], inputs, next, direct))
        return self.check_inputs(origin, real["arguments"].get(name, []), inputs, next, direct)

    def following(self, number, step):
        """The next step of the same call, where the work of a step is visible."""
        return next((later for later in self.truth.steps[number + 1:] if later["owner"] == step["owner"]), step)

    def check_content(self, name, since, now):
        if name in since["content"] and since["content"][name] != now["content"].get(name):
            return "it changed later"

    def check_inputs(self, origin, reads, inputs, next, direct):
        """No input may be missing. Following one by itself claims that there is no other."""
        known = self.truth.steps[origin]["content"]
        called = {function + "()" for caller, function, _ in self.truth.results if caller == origin}
        real = {read for read in reads if read.split(".")[0] in known or read in called}
        missing = {read for read in real if not {read, read.split(".")[0]} & set(inputs)}
        if missing:
            return f"inputs {missing} are missing"
        if next and next != direct and (not real or {read for read in real if next not in (read, read.split(".")[0])}):
            return f"followed {next}, but it read {real}"


def run_truth(generator):
    truth = Truth()
    truth.module = {"T": truth, "__name__": "__main__"}
    try:
        exec(compile("\n".join(generator.noted), "noted", "exec"), truth.module)
    except Exception:
        pass
    return truth


RECORD = """
import pathlib, sys
sys.path.insert(0, {root!r})
import backstory
from causes import statements_by_line
from recorder import Recorder
for path in pathlib.Path(sys.argv[1]).glob("*.py"):
    script, source = str(path), path.read_text("utf-8")
    recorder = Recorder(script, statements_by_line(source, script))
    error = backstory.run(compile(source, script, "exec"), recorder)
    assert sys.gettrace(), "the recording stopped early in " + script
    sys.settrace(None)
    with open(script + ".html", "w", encoding="utf-8") as page:
        page.write(backstory.build_page(recorder, source, "", error))
"""


def compare(seeds):
    """Return the false answers as (seed, problem), a count of the answers by kind, and notes on what was left out."""
    generators = {seed: Generator(seed) for seed in seeds}
    false, counts, notes = [], Counter(), Counter()
    with tempfile.TemporaryDirectory() as folder:
        for seed, generator in generators.items():
            Path(folder, f"{seed}.py").write_text("\n".join(generator.plain), "utf-8")
        subprocess.run([sys.executable, "-c", RECORD.format(root=str(ROOT)), folder], check=True, timeout=300)
        lines = subprocess.run([NODE, str(ROOT / "tests/explain_test.js"), folder],
                               check=True, stdout=subprocess.PIPE, text=True, encoding="utf-8").stdout.splitlines()
    pages = dict(map(json.loads, lines))
    for seed, generator in generators.items():
        result = Comparison(run_truth(generator), pages[f"{seed}.py.html"], generator.first, generator.plain)
        false += [(seed, problem) for problem in result.false]
        counts, notes = counts + result.counts, notes + result.notes
    return false, counts, notes


@unittest.skipUnless(NODE, "node is not installed, so the page's JavaScript cannot run here")
class RandomPrograms(unittest.TestCase):
    def test_no_false_answer(self):
        false, counts, _ = compare(range(150))
        self.assertEqual(false, [])
        self.assertGreater(counts.total(), 5_000)


if __name__ == "__main__":
    amount, start = int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 0
    false, counts, notes = [], Counter(), Counter()
    for batch in range(start, start + amount, 100):
        more, some, left_out = compare(range(batch, min(batch + 100, start + amount)))
        false, counts, notes = false + more, counts + some, notes + left_out
    for seed, problem in false[:20]:
        print(seed, problem)
    programs = len({seed for seed, _ in false})
    print(f"{amount} programs, {counts.total():,} answers, {len(false)} false in {programs} programs")
    for (how, followed), count in counts.most_common():
        print(f"{how}{', followed' if followed else ''}: {count}")
    for note, count in notes.items():
        print(f"{note}: {count}")
