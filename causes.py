"""Reads source code (never runs it) to learn which names each statement reads and writes."""
import ast
from collections import defaultdict

# Nested statements have their own steps, and a lambda only runs later.
SEPARATE = (ast.stmt, ast.ExceptHandler, ast.match_case, ast.Lambda)


def own_nodes(root):
    """All syntax nodes of one statement, or of only the header when it is a `for`, `if` or `def`."""
    nodes = [root]
    for node in nodes:
        nodes.extend(child for child in ast.iter_child_nodes(node) if not isinstance(child, SEPARATE))
    return nodes


def called_name(call):
    return getattr(call.func, "attr", getattr(call.func, "id", "?"))


def names_read(nodes):
    """Names that the code reads, and "name()" for each call."""
    reads = [node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)]
    reads += [getattr(node.target, "id", "") for node in nodes if isinstance(node, ast.AugAssign)]
    return list(dict.fromkeys(reads)) + [called_name(node) + "()" for node in nodes if isinstance(node, ast.Call)]


class Statement:
    def __init__(self, node):
        self.nodes, self.first = own_nodes(node), node.lineno
        inner = [child.lineno for child in ast.walk(node) if isinstance(child, ast.stmt) and child is not node]
        self.last = max(self.first, min(inner) - 1) if inner else node.end_lineno
        # The loop names of a comprehension are private to it, even when a variable has the same name.
        private = {name.id for part in self.nodes if isinstance(part, ast.comprehension)
                   for name in ast.walk(part.target) if isinstance(name, ast.Name)}
        self.reads = [name for name in names_read(self.nodes) if name not in private]
        self.writes = {n.id for n in self.nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} - private
        # A skipped `:=` and a bare `x: int` name a variable without setting it.
        self.always_writes = not any(isinstance(n, ast.NamedExpr) or isinstance(n, ast.AnnAssign) and not n.value
                                     for n in self.nodes)
        # A `for` sets its names only when the first line of its body comes next.
        self.loop_body = node.body[0].lineno if isinstance(node, (ast.For, ast.AsyncFor)) else None
        self.returns, self.branches = isinstance(node, ast.Return), isinstance(node, (ast.If, ast.While, ast.Match))
        # In `x = f(y)` the value is exactly what f() gave back, so y is only an indirect input.
        whole = node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) else None
        self.direct = called_name(whole) + "()" if isinstance(whole, ast.Call) else ""
        self.shared = False  # True when several statements sit on one line, where steps cannot be told apart


def statements_by_line(tree):
    nothing = Statement(ast.Pass(lineno=0, end_lineno=0))  # stands for lines without a statement, such as `except:`
    table = defaultdict(lambda: nothing)
    for statement in [Statement(node) for node in ast.walk(tree) if isinstance(node, ast.stmt)]:
        for line in range(statement.first, statement.last + 1):
            known = table.setdefault(line, statement)
            if known is not statement:
                known.shared, known.direct, known.reads = True, "", known.reads + statement.reads
    return table


def argument_reads(statement, callee_names, outside, inside):
    """Map each parameter to what its argument read. Return {} when the match is not certain.

    `outside` holds the caller's variables and `inside` the parameters, in order, with the values they received.
    """
    mentions = [node for node in statement.nodes if getattr(node, "attr", getattr(node, "id", "")) in callee_names]
    calls = [node for node in statement.nodes if isinstance(node, ast.Call) and node.func in mentions]
    if len(calls) != 1 or len(mentions) != 1 or statement.shared:
        return {}
    arguments, options = calls[0].args, {keyword.arg: keyword.value for keyword in calls[0].keywords}
    names = [name for name in inside if name not in ("self", "cls")]
    given = dict(zip(names, arguments)) | options
    # `*args` and `**options` hide which argument goes where, and a different value proves a wrong match.
    if None in options or any(isinstance(arg, ast.Starred) for arg in arguments) or any(
            getattr(given[name], "id", None) in outside and outside[given[name].id] is not inside[name]
            for name in names if name in given):
        return {}
    reads = {name: names_read(own_nodes(argument)) for name, argument in given.items()}
    return {name: tuple(read for read in reads.get(name, ()) if read in statement.reads) for name in names}
