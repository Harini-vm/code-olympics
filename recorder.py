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
        # changes maps the id of an object to its text and the step when it last changed in place.
        self.frames, self.globals, self.changes = {}, {}, {}
        self.error, self.error_step = None, None  # the latest exception and where it first showed up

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
        outer, code, inside = frame.f_back, frame.f_code, frame.f_locals
        while outer and outer not in self.frames:
            outer = outer.f_back
        caller, arguments = self.frames.get(outer), {}
        if caller and outer is frame.f_back:  # else library code made the call, and the line does not show how
            # `Order(...)` runs Order.__init__, so the class name counts as a name for the call.
            callee = (code.co_name, type(inside.get("self")).__name__)
            parameters = {name: inside[name] for name in code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]}
            arguments = argument_reads(caller.statement, callee, outer.f_globals | outer.f_locals, parameters)
        self.frames[frame] = types.SimpleNamespace(
            caller=caller, arguments=arguments, scope={} if caller else self.globals, vars={},
            statement=self.statements[0], step=None, start=0, raising=False, returning=None)
        if code.co_flags & IS_FUNCTION:
            self.add_step(frame, "call")

    def on_line(self, frame, _):
        current, statement = self.frames[frame], self.statements[frame.f_lineno]
        if statement is current.statement and not statement.shared and frame.f_lasti > current.start:
            return  # still inside the same statement: it spans several lines or holds a comprehension
        self.add_step(frame, "line")
        # Between a `return` and leaving the function only `finally` code can run, unless the `return` failed.
        if current.raising or statement.returns:
            current.returning = current.step if statement.returns else None
        current.raising, current.start = False, frame.f_lasti

    def on_exception(self, frame, error):
        self.frames[frame].raising = error[2] is not None  # the StopIteration that ends a loop has no traceback
        if error[1] is not self.error:
            self.error, self.error_step = error[1], self.frames[frame].step

    def on_return(self, frame, value):
        current, flags, name = self.frames[frame], frame.f_code.co_flags, frame.f_code.co_name
        if not current.raising:
            last, origin = current.statement, current.step if current.returning is None else current.returning
            ended = value is None and current.returning is None and not last.shared and not flags & CAN_PAUSE
            self.add_step(frame, "return")
            if current.caller and flags & IS_FUNCTION and name != "__init__":
                # Only a condition can be why a function ran out. Any other last statement is not a cause.
                reads = () if ended and not last.branches else None
                result = Variable(describe(value), origin, "ended" if ended else "returned", reads)
                current.caller.vars[f"{name}() at step {origin + 1}"] = result  # listed with the calling line
        if current.raising or not flags & CAN_PAUSE:
            del self.frames[frame]

    def add_step(self, frame, kind):
        if self.count >= STEPS_ALLOWED:
            raise SystemExit(f"stopped after {STEPS_ALLOWED:,} steps")  # which `except Exception` lets through
        current, statement = self.frames[frame], self.statements[frame.f_lineno]
        current.vars = self.observe(frame, current, statement)
        current.statement, current.step = statement, self.count
        self.steps.append(dict(number=self.count, kind=kind, name=frame.f_code.co_name, vars=current.vars,
                               line=statement.first or frame.f_lineno, reads=statement.reads, direct=statement.direct))
        self.count += 1

    def observe(self, frame, current, upcoming):
        """Look at the variables now that the previous statement is done, and note who set each one."""
        finished = current.statement
        certain = not finished.shared and not current.raising and finished.loop_body in (None, frame.f_lineno)
        written = finished.writes if certain else set()
        used = (written | set(upcoming.reads)) - set(frame.f_code.co_varnames)
        shared = {name: frame.f_globals[name] for name in sorted(used) if name in frame.f_globals}
        result = {}
        for name, value in (shared | frame.f_locals).items():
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
        if name not in current.vars and (name in frame.f_code.co_freevars or name not in frame.f_locals):
            return -1, "set"
        if current.step is None:
            reads = current.arguments.get(name)
            return current.caller.step, "unclear" if reads is None else "argument", reads
        known_text, step = self.changes.get(id(value), ("", -1))
        # A number, text or None never changes in place, but one object can serve many variables.
        if known_text != text or step <= current.step or isinstance(value, (int, float, str, type(None))):
            step = current.step
            self.changes[id(value)] = text, step
        return step, "changed"  # in this statement, or inside a function it called if we saw it there
