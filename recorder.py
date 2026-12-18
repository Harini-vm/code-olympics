"""Runs under sys.settrace and records every step of one script, with the origin of every variable."""
import types
from collections import deque, namedtuple

from causes import argument_reads
from describe import describe

STEPS_KEPT = 5_000  # only the last ones, so an endless loop cannot fill the memory or the page
STEPS_ALLOWED = 1_000_000
NOT_DATA = (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType, type)
IS_FUNCTION = 0x1  # code flag that modules and class bodies lack
CAN_PAUSE = 0x20 | 0x80 | 0x200  # code flags: generator, coroutine, async generator

# origin is the step that produced the value (-1 if it was never seen), how is a key of WHY in page.js, and
# reads lists the names that went into it (None means everything that the line of the origin read).
Variable = namedtuple("Variable", "value origin how reads", defaults=[None])


class Recorder:
    def __init__(self, script, statements):
        self.script, self.statements = script, statements
        self.steps, self.count = deque(maxlen=STEPS_KEPT), 0
        self.frames, self.globals = {}, {}
        self.changes = {}  # id of an object -> (its text, the step) when it last changed in place

    def trace(self, frame, event, value):
        """Python calls this for every call, line, return and exception."""
        name = frame.f_code.co_name
        if frame.f_code.co_filename != self.script or name.startswith("<") and name != "<module>":
            return None  # library code, lambdas and comprehensions count as part of the line that uses them
        getattr(self, "on_" + event)(frame, value)
        return self.trace

    def on_call(self, frame, _):
        if frame in self.frames:
            return  # a generator that continues
        outer, code = frame.f_back, frame.f_code
        while outer and outer not in self.frames:
            outer = outer.f_back
        caller = self.frames.get(outer)
        # `Order(...)` runs Order.__init__, so the class name counts as a name for the call.
        callee = (code.co_name, type(frame.f_locals.get("self")).__name__)
        names = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
        self.frames[frame] = types.SimpleNamespace(
            caller=caller, arguments=argument_reads(caller and caller.statement, callee, names),
            scope={} if caller else self.globals, statement=None, step=None, raising=False, vars={})
        if code.co_flags & IS_FUNCTION:
            self.add_step(frame, "call")

    def on_line(self, frame, _):
        current, statement = self.frames[frame], self.statements.get(frame.f_lineno)
        if statement and statement is current.statement and statement.last > statement.first:
            return  # still inside the same statement, which spans several lines
        self.add_step(frame, "line")
        current.raising = False

    def on_exception(self, frame, error):
        self.frames[frame].raising = error[0] is not StopIteration  # which is how every loop ends

    def on_return(self, frame, value):
        current, code = self.frames[frame], frame.f_code
        if not current.raising:
            results = {name: result for name, result in current.vars.items() if "()" in name}
            self.add_step(frame, "return")["vars"].update(results)
            if current.caller and code.co_flags & IS_FUNCTION and code.co_name != "__init__":
                how = "returned" if value is not None or current.statement and current.statement.returns else "ended"
                name = f"{code.co_name}() at step {current.step + 1}"  # kept next to the caller's variables
                current.caller.vars[name] = Variable(describe(value), current.step, how)
        if current.raising or not code.co_flags & CAN_PAUSE:
            del self.frames[frame]

    def add_step(self, frame, kind):
        if self.count >= STEPS_ALLOWED:
            raise SystemExit(f"stopped after {STEPS_ALLOWED:,} steps")  # which `except Exception` lets through
        current, statement = self.frames[frame], self.statements.get(frame.f_lineno)
        current.vars = self.observe(frame, current, statement)
        current.statement, current.step = statement, self.count
        self.steps.append({"number": self.count, "kind": kind, "name": frame.f_code.co_name, "vars": current.vars,
                           "line": statement.first if statement else frame.f_lineno or 1,
                           "reads": statement.reads if statement else []})
        self.count += 1
        return self.steps[-1]

    def observe(self, frame, current, upcoming):
        """Look at the variables now that the previous statement is done, and note who set each one."""
        finished = current.statement
        written = finished.writes if finished and not finished.shared and not current.raising else set()
        used = (written | set(upcoming.reads if upcoming else ())) - set(frame.f_code.co_varnames)
        values = {name: frame.f_globals[name] for name in used if name in frame.f_globals} | dict(frame.f_locals)
        result = {}
        for name, value in values.items():
            if not name.startswith(("__", ".")) and not issubclass(type(value), NOT_DATA):
                scope = current.scope if name in frame.f_locals else self.globals
                text = describe(value)
                same = name in scope and scope[name].value == text
                if name in written and (finished.always_writes or not same):
                    scope[name] = Variable(text, current.step, "set")
                elif not same:
                    scope[name] = Variable(text, *self.unexplained(frame, current, name, value, text))
                result[name] = scope[name]
        return result

    def unexplained(self, frame, current, name, value, text):
        """Find the origin of a new value that no assignment in this function explains."""
        if name not in current.vars:
            if name in frame.f_code.co_freevars or name not in frame.f_locals:
                return -1, "set"
            if current.step is None:
                reads = current.arguments.get(name)
                return current.caller.step, "unclear" if reads is None else "argument", tuple(reads or ())
        known_text, step = self.changes.get(id(value), ("", -1))
        if known_text != text or step <= current.step:
            step = current.step
            self.changes[id(value)] = text, step
        return step, "changed"  # in this statement, or inside a function it called if we saw it there
