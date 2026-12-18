"""Backstory runs a Python script and writes a web page that explains where a wrong value came from.

Usage: python backstory.py SCRIPT [ARGUMENTS ...]
"""
import ast
import json
import os
import sys
import traceback
import types
from pathlib import Path

from causes import statements_by_line
from recorder import Recorder


def run(code, recorder):
    """Run the script as `python SCRIPT` would. Return the exception that ended it, if any."""
    module = types.ModuleType("__main__")
    module.__file__ = recorder.script
    sys.modules["__main__"], sys.path[0] = module, os.path.dirname(recorder.script)
    sys.setrecursionlimit(sys.getrecursionlimit() + 200)  # the recorder uses some of the script's stack
    sys.settrace(recorder.trace)
    try:
        exec(code, module.__dict__)
    except BaseException as error:  # also Ctrl+C and sys.exit: the recording is worth keeping
        return error
    finally:
        recorder.complete = sys.gettrace() is not None  # Python stops tracing when a trace call fails
        sys.settrace(None)


def first_shown(recorder, error):
    """The step to show first: where the error left the script, or simply the last one."""
    trace = traceback.walk_tb(error and error.__traceback__)
    lines = [line for frame, line in trace if frame.f_code.co_filename == recorder.script]
    failed = recorder.statements.get(lines[-1]) if lines else None
    return next((step["number"] for step in reversed(recorder.steps) if failed and step["line"] == failed.first),
                recorder.count - 1)


def build_page(recorder, source, headline, error):
    table = {}  # each distinct variable state is stored once, because most do not change between steps
    for step in recorder.steps:
        step["vars"] = {name: table.setdefault(state, len(table)) for name, state in step["vars"].items()}
    data = json.dumps({"headline": headline, "start": first_shown(recorder, error), "steps": list(recorder.steps),
                       "states": [state._asdict() for state in table], "lines": source.split("\n")})
    page, code = (Path(__file__).with_name(name).read_text("utf-8") for name in ("page.html", "page.js"))
    # "<" is escaped so that a script containing "</script>" cannot break out of the data block.
    return page.replace("{{code}}", code).replace("{{recording}}", data.replace("<", "\\u003c"))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    script = Path(sys.argv[1]).resolve()
    try:
        source = script.read_text("utf-8-sig")
        tree = ast.parse(source, str(script))
    except (OSError, SyntaxError, ValueError) as problem:
        sys.exit(f"backstory: cannot run {script}: {problem}")
    recorder, sys.argv = Recorder(str(script), statements_by_line(tree)), sys.argv[1:]
    error = run(compile(tree, str(script), "exec"), recorder)
    if error and not isinstance(error, SystemExit):
        traceback.print_exception(type(error), error, error.__traceback__.tb_next)
    headline = traceback.format_exception_only(error)[-1].strip() if error else "Finished without an error"
    headline += "" if recorder.complete else " (the recording stopped early)"
    output = Path(script.stem + ".backstory.html").resolve()
    output.write_text(build_page(recorder, source, headline, error), "utf-8")
    print(f"backstory: {headline}\nbackstory: {recorder.count:,} steps, see {output.as_uri()}", file=sys.stderr)
    sys.exit(error.code if isinstance(error, SystemExit) else bool(error))


if __name__ == "__main__":
    main()
