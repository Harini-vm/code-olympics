"""Runs under sys.settrace and records each step of one script, with the origin of each variable."""
import types
from collections import deque, namedtuple

from causes import argument_reads
from describe import describe

STEPS_KEPT = 5_000  # only the last ones, so an endless loop cannot fill the memory or the page
STEPS_ALLOWED = 1_000_000
NOT_DATA = (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType, type)
IS_FUNCTION = 0x1  # code flag that modules and class bodies lack
CAN_PAUSE = 0x20 | 0x80 | 0x200  # code flags: generator, coroutine, async generator

# origin is the step that produced the value (-1 if it was never seen), how is a key of WHY in
# page.js, and reads lists the names that went into it (None: all that the line of the origin read).
Variable = namedtuple("Variable", "value origin how reads", defaults=[None])


class Recorder:
    def __init__(self, script, statements):
        self.script, self.statements = script, statements
        self.steps, self.count = deque(maxlen=STEPS_KEPT), 0
        # calls maps each running frame to what is known about it. changes maps the id of an object
        # to its text and the step when it last changed in place.
        self.calls, self.globals, self.changes = {}, {}, {}
        # The latest exception, and the step where it first showed up.
        self.error, self.error_step = None, None

    def trace(self, frame, event, value):
        """Python calls this for every call, line, return and exception."""
        name = frame.f_code.co_name
        # Library code, lambdas and comprehensions count as part of the line that uses them.
        if frame.f_code.co_filename != self.script or name.startswith("<") and name != "<module>":
            return None
        getattr(self, "on_" + event)(frame, value)
        return self.trace

    def on_call(self, frame, _):
        if frame in self.calls:
            return  # a generator that continues
        outer, code, inside = frame.f_back, frame.f_code, frame.f_locals
        while outer and outer not in self.calls:
            outer = outer.f_back
        caller, arguments = self.calls.get(outer), {}
        # If library code made the call, the caller's line does not show which arguments it used.
        if caller and outer is frame.f_back:
            # `Order(...)` runs Order.__init__, so the class name counts as a name for the call.
            callee = (code.co_name, type(inside.get("self")).__name__)
            names = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
            outside = outer.f_globals | outer.f_locals
            arguments = argument_reads(caller.statement, callee, names, outside, inside)
        self.calls[frame] = types.SimpleNamespace(
            caller=caller, arguments=arguments, scope={} if caller else self.globals, vars={}, step=None,
            statement=self.statements[0], start=0, raising=False, returning=False, result_step=self.count)

    def on_line(self, frame, _):
        call, statement = self.calls[frame], self.statements[frame.f_lineno]
        if statement is call.statement and not statement.shared and frame.f_lasti > call.start:
            return  # the same statement goes on: it spans several lines or holds a comprehension
        self.add_step(frame, "line")
        # After a `return` only `finally` code can still run, unless the `return` itself failed.
        if statement.returns or call.raising or not call.returning:
            call.returning, call.result_step = statement.returns, call.step
        call.raising, call.start = False, frame.f_lasti

    def on_exception(self, frame, error):
        # The StopIteration that ends a loop has no traceback.
        self.calls[frame].raising = error[2] is not None
        # An error thrown into a generator can arrive before its first step. Then its caller counts.
        if error[1] is not self.error or self.error_step is None:
            self.error, self.error_step = error[1], self.calls[frame].step

    def on_return(self, frame, value):
        call, flags, name = self.calls[frame], frame.f_code.co_flags, frame.f_code.co_name
        if not call.raising:
            last, origin = call.statement, call.result_step
            # On a shared line or in a generator, a `return` or `yield` can hide.
            ended = value is None and not (call.returning or last.shared or flags & CAN_PAUSE)
            self.add_step(frame, "return")
            if call.caller and flags & IS_FUNCTION and name != "__init__":
                # Only a condition can be why a function ran out. Another last statement is no cause.
                reads = () if ended and not last.branches else None
                result = Variable(describe(value), origin, "ended" if ended else "returned", reads)
                call.caller.vars[f"{name}() at step {origin + 1}"] = result
        if call.raising or not flags & CAN_PAUSE:
            del self.calls[frame]

    def add_step(self, frame, kind):
        if self.count >= STEPS_ALLOWED:
            # `except Exception` lets a SystemExit through.
            raise SystemExit(f"stopped after {STEPS_ALLOWED:,} steps")
        call, statement = self.calls[frame], self.statements[frame.f_lineno]
        call.vars = self.observe(frame, call, statement)
        call.statement, call.step = statement, self.count
        self.steps.append(dict(kind=kind, name=frame.f_code.co_name, vars=call.vars, direct=statement.direct,
                               line=statement.first or frame.f_lineno, reads=statement.reads))
        self.count += 1

    def observe(self, frame, call, upcoming):
        """Look at the variables now that the previous statement is done. Note who set each one."""
        finished = call.statement
        certain = not finished.shared and not call.raising
        written = finished.writes if certain and finished.loop_body in (None, frame.f_lineno) else set()
        used = (written | set(upcoming.reads)) - set(frame.f_code.co_varnames)
        shared = {name: frame.f_globals[name] for name in sorted(used) if name in frame.f_globals}
        result = {}
        for name, value in (shared | frame.f_locals).items():
            if not name.startswith(("__", ".")) and not issubclass(type(value), NOT_DATA):
                scope = call.scope if name in frame.f_locals else self.globals
                text = describe(value)
                changed = name not in scope or scope[name].value != text
                if name in written and (changed or finished.always_writes):
                    scope[name] = Variable(text, call.step, "set")
                elif changed:
                    scope[name] = self.unexplained(frame, call, name, value, text)
                result[name] = scope[name]
        return result

    def unexplained(self, frame, call, name, value, text):
        """Find the origin of a new value that no assignment in this function explains."""
        if name not in call.vars and (name in frame.f_code.co_freevars or name not in frame.f_locals):
            return Variable(text, -1, "set")
        if call.step is None:
            reads = call.arguments.get(name)
            return Variable(text, call.caller.step, "unclear" if reads is None else "argument", reads)
        known_text, step = self.changes.get(id(value), ("", -1))
        if known_text != text or step <= call.step or isinstance(value, (int, float, str, type(None))):
            step = call.step
            self.changes[id(value)] = text, step
        # In this statement, or inside a function that it called if we saw it there.
        return Variable(text, step, "changed")
