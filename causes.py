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


def names_read(nodes):
    """Names that the code reads, and "name()" for each call."""
    reads = [name.id for name in only(nodes, ast.Name) if isinstance(name.ctx, ast.Load)]
    reads += [name_of(change.target) for change in only(nodes, ast.AugAssign)]
    return list(dict.fromkeys(reads)) + [name_of(call.func) + "()" for call in only(nodes, ast.Call)]


class Statement:
    def __init__(self, node):
        self.nodes, self.first = own_nodes(node), node.lineno
        inner = [child.lineno for child in only(ast.walk(node), ast.stmt) if child is not node]
        self.last = max(self.first, min(inner) - 1) if inner else node.end_lineno
        # The loop names of a comprehension are private to it, even if a variable has the same name.
        private = {name.id for part in only(self.nodes, ast.comprehension)
                   for name in only(ast.walk(part.target), ast.Name)}
        self.reads = [name for name in names_read(self.nodes) if name not in private]
        self.writes = {n.id for n in only(self.nodes, ast.Name) if isinstance(n.ctx, ast.Store)} - private
        # A skipped `:=` and a bare `x: int` name a variable without setting it.
        bare = isinstance(node, ast.AnnAssign) and not node.value
        self.always_writes = not bare and not only(self.nodes, ast.NamedExpr)
        # A `for` sets its names only when the first line of its body comes next.
        self.loop_body = node.body[0].lineno if isinstance(node, (ast.For, ast.AsyncFor)) else None
        self.returns = isinstance(node, ast.Return)
        self.branches = isinstance(node, (ast.If, ast.While, ast.Match))
        # In `x = f(y)` the value is exactly what f() gave back, so y is only an indirect input.
        whole = node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) else None
        self.direct = name_of(whole.func) + "()" if isinstance(whole, ast.Call) else ""
        # True when several statements sit on one line, where steps cannot be told apart.
        self.shared = False


def statements_by_line(tree):
    # Lines without a statement, such as `except:`, get an empty one.
    table = defaultdict(lambda: Statement(ast.Pass(lineno=0, end_lineno=0)))
    for statement in map(Statement, only(ast.walk(tree), ast.stmt)):
        for line in range(statement.first, statement.last + 1):
            known = table.setdefault(line, statement)
            if known is not statement:
                known.shared, known.direct, known.reads = True, "", known.reads + statement.reads
    return table


def argument_reads(statement, callee_names, parameters, outside, inside):
    """Map each parameter to what its argument read. Return {} when the match is not certain.

    `outside` holds the caller's variables, and `inside` those of the function that was called.
    """
    mentions = [node for node in statement.nodes if name_of(node) in callee_names]
    calls = [call for call in only(statement.nodes, ast.Call) if call.func in mentions]
    if len(calls) != 1 or len(mentions) != 1 or statement.shared:
        return {}
    options = {keyword.arg: keyword.value for keyword in calls[0].keywords}
    names = [name for name in parameters if name not in ("self", "cls")]
    given = dict(zip(names, calls[0].args)) | options
    for name, argument in given.items():
        variable = getattr(argument, "id", None)
        # `*args` and `**options` hide which argument goes where.
        hidden = name is None or isinstance(argument, ast.Starred)
        # A different value proves a wrong match.
        if hidden or name in inside and variable in outside and outside[variable] is not inside[name]:
            return {}
    reads = {name: names_read(own_nodes(argument)) for name, argument in given.items()}
    return {name: tuple(sorted(set(reads.get(name, ())) & set(statement.reads))) for name in names}
