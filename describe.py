"""Turns any value into short text without running the script's own code."""
import sys
from itertools import islice

ITEMS_SHOWN = (30, 12, 4, 0)  # per nesting level, so one huge value cannot freeze the recording
TEXT_SHOWN = 200
CONTAINERS = {dict: "{}", list: "[]", tuple: "()", set: "{}", frozenset: "{}"}


def describe(value, level=0):
    """Anything shortened contains "…", so that the reader knows that this is not the whole value.

    A __repr__ written in the script is never called: it could crash, be slow or change the program.
    """
    kind = type(value)
    for base, (left, right) in CONTAINERS.items():
        if issubclass(kind, base):
            return left + describe_items(value, base, level) + right
    try:
        if kind.__module__.split(".")[0] not in sys.stdlib_module_names:
            attributes = object.__getattribute__(value, "__dict__")
            return f"{kind.__name__}({describe_items(attributes, dict, level)})"
        text = repr(value[:TEXT_SHOWN + 1] if kind in (str, bytes) else value)
    except Exception:
        # No __dict__, a huge number, or a built-in container of objects with a broken __repr__.
        return f"<{kind.__name__}…>"
    # "<...>" is a handle such as an open file: it can change inside while its text stays the same.
    return text[:TEXT_SHOWN] + "…" * (len(text) > TEXT_SHOWN or text.startswith("<"))


def describe_items(items, base, level):
    """Use the base class's own methods, because a subclass in the script may override them."""
    size = base.__len__(items)
    # Entries are (key, value) or (value,).
    entries = islice(dict.items(items) if base is dict else zip(base.__iter__(items)), ITEMS_SHOWN[level])
    parts = [": ".join(describe(part, level + 1) for part in entry) for entry in entries]
    return ", ".join(parts + [f"…{size} items"] * (size > len(parts)))
