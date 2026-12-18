"""Reads source code (never runs it) to learn which names each statement reads and writes."""
import ast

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
    """Names that the code reads, and "name()" for each call. Skips loop names private to a comprehension."""
    private = {name.id for node in nodes if isinstance(node, ast.comprehension)
               for name in ast.walk(node.target) if isinstance(name, ast.Name)}
    calls = [node for node in nodes if isinstance(node, ast.Call)]
    reads = [node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)]
    reads += [getattr(node.target, "id", "") for node in nodes if isinstance(node, ast.AugAssign)]
    return [name for name in dict.fromkeys(reads) if name not in private] + [called_name(call) + "()" for call in calls]


class Statement:
    def __init__(self, node):
        self.nodes = own_nodes(node)
        self.first = min(part.lineno for part in [node, *getattr(node, "decorator_list", [])])
        inner = [child.lineno for child in ast.walk(node) if isinstance(child, ast.stmt) and child is not node]
        self.last = max(self.first, min(inner) - 1) if inner else node.end_lineno
        self.reads = names_read(self.nodes)
        self.writes = {n.id for n in self.nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        # A `for` that has run out, a skipped `:=` and a bare `x: int` name a variable without setting it.
        self.always_writes = not any(isinstance(n, (ast.For, ast.AsyncFor, ast.NamedExpr, ast.AnnAssign))
                                     for n in self.nodes)
        self.returns = any(isinstance(n, (ast.Return, ast.Yield, ast.YieldFrom)) for n in self.nodes)
        self.shared = False  # True when several statements sit on one line, where steps cannot be told apart


def statements_by_line(tree):
    table = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt):
            statement = Statement(node)
            for line in range(statement.first, statement.last + 1):
                if table.setdefault(line, statement) is not statement:
                    table[line].shared = True
    return table


def argument_reads(statement, callee_names, parameters):
    """Map each parameter to what its argument read. Return {} when the match is not certain."""
    nodes = statement.nodes if statement and not statement.shared else []
    calls = [node for node in nodes if isinstance(node, ast.Call) and called_name(node) in callee_names]
    if len(calls) != 1:
        return {}
    arguments, options = calls[0].args, {keyword.arg: keyword.value for keyword in calls[0].keywords}
    # `*args`, `**options` and an explicit `Base.method(self, ...)` hide which argument goes where.
    if None in options or any(isinstance(arg, ast.Starred) or getattr(arg, "id", "") == "self" for arg in arguments):
        return {}
    names = [name for name in parameters if name not in ("self", "cls")]
    given = dict(zip(names, arguments)) | options
    return {name: names_read(own_nodes(given[name])) if name in given else [] for name in names}
