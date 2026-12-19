"""Reads source code (never runs it) to learn which names each statement reads and writes."""
import ast
from collections import defaultdict

# Nested statements have their own steps, and a lambda only runs later.
SEPARATE = (ast.stmt, ast.ExceptHandler, ast.match_case, ast.Lambda)


def only(nodes, kind):
    return [node for node in nodes if isinstance(node, kind)]


def own_nodes(root):
    """All syntax nodes of one statement, or only of its header if it is a `for`, `if` or `def`."""
    nodes = [root]
    for node in nodes:
        nodes.extend(child for child in ast.iter_child_nodes(node) if not isinstance(child, SEPARATE))
    return nodes


def name_of(node):
    """`price` for both `price` and `item.price`."""
    return getattr(node, "attr", getattr(node, "id", ""))


def paths(nodes, context):
    """Each `price` or `item.price` that the code loads or stores. `item` alone is then left out."""
    attributes = {node.value: node for node in only(nodes, ast.Attribute)}
    used = [attributes.get(name, name) for name in only(nodes, ast.Name)]
    return [ast.unparse(node) for node in used if isinstance(node.ctx, context)]


def names_read(nodes):
    """Names and attributes that the code reads, and "name()" for each call."""
    reads = paths(nodes, ast.Load) + [ast.unparse(change.target) for change in only(nodes, ast.AugAssign)]
    return list(dict.fromkeys(reads)) + [name_of(call.func) + "()" for call in only(nodes, ast.Call)]


class Statement:
    def __init__(self, node):
        self.nodes, self.first, self.kinds = own_nodes(node), node.lineno, [type(node).__name__]
        # The first node is the statement itself, and it ends only after its body.
        self.last = max([self.first] + [getattr(part, "end_lineno", 0) for part in self.nodes[1:]])
        # In `[item for item in items]`, `item` is private, even if a variable has the same name.
        loops = only(self.nodes, ast.comprehension)
        private = [name for loop in loops for name in only(ast.walk(loop.target), ast.Name)]
        # In `[item for item in item.parts]`, the last part still means the variable outside.
        looped = [path for loop in loops for path in paths([*ast.walk(loop.iter)], ast.Load)]
        self.sure = [name for name in names_read(self.nodes) if name.split(".")[0] not in {var.id for var in private}]
        self.reads = list(dict.fromkeys(self.sure + looped))
        sets = getattr(node, "value", True)  # a bare `x: int` has no value and sets nothing
        self.writes = set(paths([part for part in self.nodes if sets and part not in private], ast.Store))
        # `item.price = 5` uses `item`, but the new price does not come from it.
        self.objects = [path.split(".")[0] for path in paths(self.nodes, (ast.Store, ast.Del)) if "." in path]
        # A `:=` can be skipped. Then it is not certain that this statement set the name.
        self.how = "changed" if only(self.nodes, ast.NamedExpr) else "set"
        # A `for` sets its names only when the first line of its body comes next.
        self.loop_body = node.body[0].lineno if isinstance(node, (ast.For, ast.AsyncFor)) else None
        # In `x = f(y)` the value is exactly what f() gave back, so y is only an indirect input.
        whole = node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) else None
        self.direct = name_of(whole.func) + "()" if isinstance(whole, ast.Call) else ""


def statements_by_line(source, script):
    # Lines without a statement, such as `except:`, get an empty one.
    table = defaultdict(lambda: Statement(ast.Pass(lineno=0, end_lineno=0)))
    for statement in map(Statement, only(ast.walk(ast.parse(source, script)), ast.stmt)):
        for line in range(statement.first, statement.last + 1):
            known = table.setdefault(line, statement)
            if known is not statement:  # steps cannot tell apart what each of them did
                known.kinds, known.direct, known.how = known.kinds + statement.kinds, None, "changed"
                known.reads, known.objects = known.reads + statement.reads, known.objects + statement.objects
                known.writes = known.writes | statement.writes
    return table


def argument_reads(statement, code, outside, inside):
    """Map each parameter to "argument" and what its argument read, or return {} if that is not certain.

    `outside` holds the caller's variables, and `inside` those of the function that runs `code`.
    """
    # `Order(...)` runs Order.__init__, so the class name counts as a name for the call.
    callee = (code.co_name, type(inside.get("self")).__name__)
    mentions = [node for node in statement.nodes if name_of(node) in callee]
    calls = [call for call in only(statement.nodes, ast.Call) if call.func in mentions]
    if len(calls) != 1 or len(mentions) != 1 or len(statement.kinds) > 1:
        return {}
    names = [arg for arg in code.co_varnames[:code.co_argcount + code.co_kwonlyargcount] if arg not in ("self", "cls")]
    given = dict(zip(names, calls[0].args)) | {option.arg: option.value for option in calls[0].keywords}
    for name, argument in given.items():
        passed = outside.get(getattr(argument, "id", None), inside.get(name))
        # `*args` and `**options` hide which argument goes where. Another value proves a wrong match.
        if name is None or isinstance(argument, ast.Starred) or inside.get(name, passed) is not passed:
            return {}
    reads = dict.fromkeys(names, ()) | {name: tuple(Statement(argument).reads) for name, argument in given.items()}
    # In `[f(n) for n in data]`, `n` exists only inside the line. Then all that the line read can be the source.
    return {name: ("argument", read if {*read} <= {*statement.sure} else None) for name, read in reads.items()}
