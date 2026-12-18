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
        self.nodes, self.first = own_nodes(node), node.lineno
        # The first node is the statement itself, and it ends only after its body.
        self.last = max([self.first] + [getattr(part, "end_lineno", 0) for part in self.nodes[1:]])
        # The loop names of a comprehension are private to it, even if a variable has the same name.
        private = {name.id for part in only(self.nodes, ast.comprehension)
                   for name in only(ast.walk(part.target), ast.Name)}
        self.reads = [name for name in names_read(self.nodes) if name.split(".")[0] not in private]
        self.writes = set(paths(self.nodes, ast.Store)) - private
        # `item.price = 5` uses `item`, but the new price does not come from it.
        self.objects = [path.split(".")[0] for path in paths(self.nodes, (ast.Store, ast.Del)) if "." in path]
        # A skipped `:=` and a bare `x: int` name a variable without setting it.
        self.always_writes = getattr(node, "value", node) and not only(self.nodes, ast.NamedExpr)
        # A `for` sets its names only when the first line of its body comes next.
        self.loop_body = node.body[0].lineno if isinstance(node, (ast.For, ast.AsyncFor)) else None
        # "Several" when more statements share the line, where steps cannot be told apart.
        self.kind = type(node).__name__
        # In `x = f(y)` the value is exactly what f() gave back, so y is only an indirect input.
        whole = node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) else None
        self.direct = name_of(whole.func) + "()" if isinstance(whole, ast.Call) else ""


def statements_by_line(tree):
    # Lines without a statement, such as `except:`, get an empty one.
    table = defaultdict(lambda: Statement(ast.Pass(lineno=0, end_lineno=0)))
    for statement in map(Statement, only(ast.walk(tree), ast.stmt)):
        for line in range(statement.first, statement.last + 1):
            known = table.setdefault(line, statement)
            if known is not statement:
                known.kind, known.direct, known.writes = "Several", "", set()
                known.reads, known.objects = known.reads + statement.reads, known.objects + statement.objects
    return table


def argument_reads(statement, code, outside, inside):
    """Map each parameter to what its argument read. Return {} when the match is not certain.

    `outside` holds the caller's variables, and `inside` those of the function that runs `code`.
    """
    # `Order(...)` runs Order.__init__, so the class name counts as a name for the call.
    callee = (code.co_name, type(inside.get("self")).__name__)
    mentions = [node for node in statement.nodes if name_of(node) in callee]
    calls = [call for call in only(statement.nodes, ast.Call) if call.func in mentions]
    if len(calls) != 1 or len(mentions) != 1 or statement.kind == "Several":
        return {}
    parameters = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
    names = [name for name in parameters if name not in ("self", "cls")]
    given = dict(zip(names, calls[0].args)) | {option.arg: option.value for option in calls[0].keywords}
    for name, argument in given.items():
        passed = outside.get(getattr(argument, "id", None), inside.get(name))
        # `*args` and `**options` hide which argument goes where. Another value proves a wrong match.
        if name is None or isinstance(argument, ast.Starred) or inside.get(name, passed) is not passed:
            return {}
    reads = {name: names_read(own_nodes(argument)) for name, argument in given.items()}
    return {name: tuple(sorted(set(reads.get(name, ())) & set(statement.reads))) for name in names}
