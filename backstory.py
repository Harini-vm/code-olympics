"""Backstory runs a Python script and writes a web page that explains where a wrong value came from.

Usage: python backstory.py SCRIPT [ARGUMENTS ...]
"""
import json
import sys
import traceback
import types
import webbrowser
from pathlib import Path

from causes import statements_by_line
from recorder import Recorder


def run(code, recorder):
    """Run the script as `python SCRIPT` would. Return the exception that ended it, if any."""
    module = types.ModuleType("__main__")
    module.__file__ = recorder.script
    sys.modules["__main__"], sys.path[0] = module, str(Path(recorder.script).parent)
    # The recorder uses some of the script's stack.
    sys.setrecursionlimit(sys.getrecursionlimit() + 200)
    sys.settrace(recorder.trace)
    try:
        exec(code, module.__dict__)
    except BaseException as error:  # also Ctrl+C and sys.exit: the recording is worth keeping
        return error


def build_page(recorder, source, headline, error):
    table = {}  # stores each distinct variable only once, because most stay the same for many steps
    for step in recorder.steps:
        step["vars"] = {name: table.setdefault(value, len(table)) for name, value in step["vars"].items()}
    start = recorder.error_step if error and error is recorder.error else recorder.count - 1
    data = json.dumps(dict(headline=headline, lines=source.split("\n"), variables=[value._asdict() for value in table],
                           steps=list(recorder.steps), start=start, oldest=recorder.count - len(recorder.steps)))
    page, code = (Path(__file__).with_name(name).read_text("utf-8") for name in ("page.html", "page.js"))
    # "<" is escaped so that a script containing "</script>" cannot break out of the data block.
    return page.replace("{{code}}", code).replace("{{recording}}", data.replace("<", "\\u003c"))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    script = Path(sys.argv[1]).resolve()
    source = script.read_text("utf-8-sig")
    recorder, sys.argv = Recorder(str(script), statements_by_line(source, str(script))), sys.argv[1:]
    error = run(compile(source, str(script), "exec"), recorder)
    if error and not isinstance(error, SystemExit):
        traceback.print_exception(type(error), error, error.__traceback__.tb_next)
    headline = traceback.format_exception_only(error)[-1].strip() if error else "Finished, no error"
    # Python stops tracing when a trace call fails.
    headline += "" if sys.gettrace() else " (the recording stopped early)"
    sys.settrace(None)
    output = Path(script.stem + ".backstory.html").resolve()
    output.write_text(build_page(recorder, source, headline, error), "utf-8")
    print(f"backstory: {headline}, {recorder.count:,} steps\n{output.as_uri()}", file=sys.stderr)
    if sys.stderr.isatty():  # a person is watching, not a test or another program
        webbrowser.open(output.as_uri())
    sys.exit(error.code if isinstance(error, SystemExit) else bool(error))


if __name__ == "__main__":
    try:
        main()
    except (OSError, SyntaxError, ValueError) as problem:
        # The script's own errors end up on the page. This is a file that cannot be read or written.
        sys.exit(f"backstory: {type(problem).__name__}: {problem}")
