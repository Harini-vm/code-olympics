"""Runs under sys.settrace and records each step of one script, with the origin of each variable."""
import types
import weakref
from collections import deque, namedtuple

from causes import argument_reads
from describe import describe

NOT_DATA = (types.ModuleType, types.FunctionType, types.BuiltinFunctionType, types.MethodType, type)
IS_FUNCTION = 0x1  # code flag that modules and class bodies lack
CAN_PAUSE = 0x20 | 0x80 | 0x200  # code flags: generator, coroutine, async generator

# origin is the step that produced the value (-1 if it was never seen), how is a key of WHY in
# page.js, and reads lists the names that went into it. None stands for all that the line of the
# origin read.
Variable = namedtuple("Variable", "value origin how reads", defaults=[None])


def locals_of(frame):
    """On Python 3.12, f_locals of a module can be wrong after a comprehension."""
    return frame.f_globals if frame.f_code.co_name == "<module>" else frame.f_locals


class Recorder:
    def __init__(self, script, statements):
        self.script, self.statements = script, statements
        # Keeps only the last steps, so an endless loop cannot fill the memory or the page.
        self.steps, self.count = deque(maxlen=5_000), 0
        # calls maps each running frame to what is known about it.
        self.calls, self.globals, self.attributes = {}, {}, {}
        # The latest exception, and the step where it first showed up.
        self.error = self.error_step = None

    def trace(self, frame, event, value):
        """Python calls this for every call, line, return and exception."""
        name = frame.f_code.co_name
        # Library code, lambdas and comprehensions count as part of the line that uses them.
        if frame.f_code.co_filename == self.script and (name[0] != "<" or name == "<module>"):
            getattr(self, "on_" + event)(frame, value)
            return self.trace

    def on_call(self, frame, _):
        outer = frame.f_back
        while outer and outer not in self.calls:
            outer = outer.f_back
        caller, reads = self.calls.get(outer), {}
        # If library code made the call, the caller's line does not show which arguments it used.
        if caller and outer is frame.f_back:
            reads = argument_reads(caller.statement, frame.f_code, outer.f_globals | locals_of(outer), frame.f_locals)
        # A generator that continues is already known.
        self.calls.setdefault(frame, types.SimpleNamespace(
            caller=caller, arguments=reads, scope={} if caller else self.globals, vars={}, step=None,
            statement=self.statements[0], start=0, raising=False, returning=False, result_step=self.count))

    def on_line(self, frame, _):
        call, statement = self.calls[frame], self.statements[frame.f_lineno]
        if statement is call.statement and len(statement.kinds) == 1 and frame.f_lasti > call.start:
            return  # the same statement goes on: it spans several lines or holds a comprehension
        self.add_step(frame)
        # After a `return` only `finally` code can still run, unless the `return` itself failed.
        if statement.kinds == ["Return"] or call.raising or not call.returning:
            call.returning, call.result_step = statement.kinds == ["Return"], call.step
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
            # On a line with several statements, or in a generator, a `return` or `yield` can hide.
            ended = value is None and not (call.returning or "Return" in call.statement.kinds or flags & CAN_PAUSE)
            # Only a condition can be why a function ran out. Another last statement is no cause.
            reads = () if ended and call.statement.kinds not in (["If"], ["While"], ["Match"]) else None
            self.add_step(frame)
            if call.caller and flags & IS_FUNCTION and name != "__init__":
                result = Variable(describe(value), call.result_step, "ended" if ended else "returned", reads)
                call.caller.vars[f"{name}() at step {call.result_step + 1}"] = result
        if call.raising or not flags & CAN_PAUSE:
            del self.calls[frame]

    def add_step(self, frame):
        call, statement = self.calls[frame], self.statements[frame.f_lineno]
        call.vars, call.statement, call.step = self.observe(frame, call, statement), statement, self.count
        self.steps.append(dict(name=frame.f_code.co_name, line=statement.first or frame.f_lineno, vars=call.vars,
                               direct=statement.direct, reads=statement.reads, objects=statement.objects))
        self.count += 1

    def observe(self, frame, call, upcoming):
        """Look at the variables now that the previous statement is done. Note who set each one."""
        finished = call.statement
        written = finished.writes if not call.raising and finished.loop_body in (None, frame.f_lineno) else set()
        # The written names come first: `a.x = 1` also sets `b.x` if both are names of the same object.
        used = sorted(written) + upcoming.reads + upcoming.objects
        names = {name.split(".")[0] for name in used} & (frame.f_globals.keys() - frame.f_code.co_varnames)
        local, result = locals_of(frame), {}
        values = {name: frame.f_globals[name] for name in sorted(names)} | local
        for name, value in values.items():
            if not name.startswith(("__", ".")) and not issubclass(type(value), NOT_DATA):
                scope, text = call.scope if name in local else self.globals, describe(value)
                if name in written:
                    scope[name] = Variable(text, call.step, finished.how)
                elif name not in scope or scope[name].value != text:
                    scope[name] = self.unexplained(frame, call, name, text)
                result[name] = scope[name]
        for name in used:
            self.observe_attribute(name, values, written, call.step, finished.how, result)
        return result

    def observe_attribute(self, path, values, written, step, how, result):
        """Add `item.price` to the result if its origin is known. It is the same in every function."""
        name, _, attribute = path.partition(".")
        try:
            # Looks only at what the object itself stores, so no code of the script can run.
            text = describe(object.__getattribute__(values[name], "__dict__")[attribute])
            # A weak reference keeps no object alive, and no later object can be mistaken for it.
            owner = weakref.ref(values[name])
        except (AttributeError, KeyError, TypeError):
            return
        if path in written and name not in written:
            self.attributes[id(owner), attribute] = owner, Variable(text, step, how)
        _, known = self.attributes.get((id(owner), attribute), (owner, None))
        if known and known.value == text:
            result[path] = known

    def unexplained(self, frame, call, name, text):
        """Find the origin of a new value that no assignment in this function explains."""
        if name not in call.vars and (name in frame.f_code.co_freevars or name not in locals_of(frame)):
            return Variable(text, -1, "set")
        if call.step is None:
            return Variable(text, call.caller.step, *call.arguments.get(name, ("unclear", None)))
        return Variable(text, call.step, "changed")
