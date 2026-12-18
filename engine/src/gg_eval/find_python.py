"""Finds LangGraph graphs and Deep Agents in Python code by reading it. Nothing is imported or run.

It follows one file at a time: what a name was imported as, which variables hold a graph, and which functions return
one. It doesn't follow a graph from one file into another.
"""

import ast
import warnings
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace

GRAPH, BUILDER = "graph", "builder"

# What makes a graph: the package it has to come from, whether it still needs compiling, and what to call it.
MAKERS = {
    "create_deep_agent": ("deepagents", GRAPH, "Deep Agents"),
    "async_create_deep_agent": ("deepagents", GRAPH, "Deep Agents"),
    "create_agent": ("langchain.agents", GRAPH, "LangChain"),
    "create_react_agent": ("langgraph.prebuilt", GRAPH, "LangGraph"),
    "StateGraph": ("langgraph", BUILDER, "LangGraph"),
    "create_supervisor": ("langgraph_supervisor", BUILDER, "LangGraph"),
    "create_swarm": ("langgraph_swarm", BUILDER, "LangGraph"),
}


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCTIONS, ast.ClassDef, ast.Lambda)


@dataclass(frozen=True)
class Made:
    kind: str
    label: str
    name: str | None = None
    """The name the code gives the agent, as in `create_agent(name="research")`."""
    via: frozenset[str] = frozenset()
    """The functions in the file that it was returned by on its way here."""


@dataclass
class InCode:
    name: str
    """The variable that holds the graph, or the function that returns it when called with no arguments."""
    made: Made
    also: list[str] = field(default_factory=list)
    """Other names in the file for the same graph."""


@dataclass
class InFile:
    agents: list[InCode] = field(default_factory=list)
    out_of_reach: list[str] = field(default_factory=list)
    """Where the file makes a graph, when it has none that gg-eval could run."""


def may_make_a_graph(source: bytes) -> bool:
    """Lets most files be skipped without parsing them."""
    return any(name.encode() in source for name in MAKERS)


def read(source: bytes) -> InFile:
    """Raises SyntaxError, ValueError or RecursionError for a file that Python can't parse."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
    return _Reader(tree).read()


class _Names(dict[str, Made]):
    """What the names in one part of the file hold: graphs, and whatever was imported there."""

    def __init__(self, held: dict[str, Made], imported: dict[str, str]) -> None:
        super().__init__(held)
        self.imported = imported


class _Reader:
    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.factories: dict[str, Made] = {}
        self.functions = [node for node in tree.body if isinstance(node, _FUNCTIONS)]
        self.waited_for = {f.name for f in self.functions if isinstance(f, ast.AsyncFunctionDef)}
        # What runs when the file is imported: not the block that only runs when it is started as a script.
        scripts = [node for node in tree.body if isinstance(node, ast.If) and _runs_as_script(node.test)]
        self.scripts = [list(_own(node.body)) for node in scripts]
        self.top = list(_own([*(n for n in tree.body if n not in scripts), *(n for s in scripts for n in s.orelse)]))
        self.imported = dict(_imports(self.top))

    def read(self) -> InFile:
        variables = _Names({}, self.imported)
        parts: set[int] = set()
        # A function may return what another one makes, and a variable what a function returns.
        for _ in range(10):
            parts = set()
            variables = self._variables(self.top, _Names({}, self.imported), parts)
            factories = {f.name: made for f in self.functions if (made := self._returned(f, variables))}
            settled = factories == self.factories
            self.factories = factories
            if settled:
                break

        helpers = frozenset().union(*(made.via for made in (*variables.values(), *self.factories.values())))
        # By the graph itself, since one graph can have several names.
        found: dict[int, InCode] = {}
        for name, made in variables.items():
            if same := found.get(id(made)):
                same.also.append(same.name)
                same.name = name
            else:
                found[id(made)] = InCode(name, made)
        out_of_reach = []
        for node in self.tree.body:
            if isinstance(node, _FUNCTIONS) and (made := self.factories.get(node.name)):
                if same := found.get(id(made)):
                    same.also.append(node.name)
                elif node.name in helpers:
                    continue
                elif _takes_nothing(node):
                    found[id(made)] = InCode(node.name, made)
                else:
                    out_of_reach.append(f"{node.name}() takes arguments")
            elif isinstance(node, _FUNCTIONS) and self._builds(node, variables):
                out_of_reach.append(f"inside {node.name}()")
            elif isinstance(node, ast.ClassDef):
                methods = (n for n in ast.walk(node) if isinstance(n, _FUNCTIONS) and self._builds(n, variables))
                if self._builds_here(_own(node.body), variables):
                    out_of_reach.append(f"inside class {node.name}")
                elif method := next(methods, None):
                    out_of_reach.append(f"inside {node.name}.{method.name}()")
        if any(self._builds_here(script, variables) for script in self.scripts):
            out_of_reach.append('under `if __name__ == "__main__"`')
        if self._builds_here(self.top, variables):
            out_of_reach.append("at the top of the file, but not in a variable of its own")

        # A graph that was handed to another is a part of that one, such as a subgraph.
        whole = [f for graph, f in found.items() if graph not in parts]
        # A graph that was never compiled can still be run, but it's only the agent when nothing else is.
        agents = [f for f in whole if f.made.kind == GRAPH or f.name in self.factories] or whole
        # One place is enough to say that the file has an agent.
        return InFile(agents, [] if agents else out_of_reach[:1])

    def _maker(self, function: ast.expr, names: _Names) -> tuple[str, str] | None:
        attributes = []
        while isinstance(function, ast.Attribute):
            attributes.append(function.attr)
            function = function.value
        if not isinstance(function, ast.Name) or function.id not in names.imported:
            return None
        module, _, name = ".".join([names.imported[function.id], *reversed(attributes)]).rpartition(".")
        package, kind, label = MAKERS.get(name, ("", "", ""))
        return (kind, label) if package and f"{module}.".startswith(f"{package}.") else None

    def _made(self, value: ast.expr, names: _Names, waited: bool = False) -> Made | None:
        if isinstance(value, ast.Await):
            return self._made(value.value, names, waited=True)
        if isinstance(value, ast.Name):
            return names.get(value.id)
        if isinstance(value, ast.IfExp):
            return self._made(value.body, names) or self._made(value.orelse, names)
        if not isinstance(value, ast.Call):
            return None
        if maker := self._maker(value.func, names):
            return Made(*maker, name=_name(value))
        if isinstance(value.func, ast.Name):
            made = self.factories.get(value.func.id)
            # Calling an `async def` without waiting for it doesn't give the graph.
            if made is None or (value.func.id in self.waited_for) != waited:
                return None
            return replace(made, via=made.via | {value.func.id})
        if isinstance(value.func, ast.Attribute) and (made := self._made(value.func.value, names)):
            if made.kind == BUILDER:
                # A builder's other methods return the builder.
                compiles = value.func.attr == "compile"
                return replace(made, kind=GRAPH, name=_name(value) or made.name) if compiles else made
            if value.func.attr == "with_config":
                # A graph of its own, since two of them from one graph can behave differently.
                return replace(made)
        return None

    def _is_new_graph(self, node: ast.AST, names: _Names) -> bool:
        if not isinstance(node, ast.Call):
            return False
        if maker := self._maker(node.func, names):
            return maker[0] == GRAPH
        made = self._made(node, names)
        return made is not None and made.kind == GRAPH and getattr(node.func, "attr", None) == "compile"

    def _variables(self, nodes: Iterable[ast.AST], names: _Names, parts: set[int] | None = None) -> _Names:
        """Follows the assignments in order. `parts` collects the graphs that are handed to another one."""
        noted = set()
        for node in nodes:
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign | ast.NamedExpr):
                targets, value = [node.target], node.value
            else:
                targets, value = [], None
            if parts is not None:
                # Before the names change, because a graph may be handed to the one that takes over its name.
                for call in ast.walk(value) if value else [node]:
                    if isinstance(call, ast.Call) and id(call) not in noted:
                        noted.add(id(call))
                        parts |= self._handed_over(call, names)
            made = self._made(value, names) if value else None
            for target in targets:
                if isinstance(target, ast.Name) and made:
                    names[target.id] = made
                elif isinstance(target, ast.Name):
                    names.pop(target.id, None)
        return names

    def _handed_over(self, call: ast.Call, names: _Names) -> set[int]:
        builder = isinstance(call.func, ast.Attribute) and self._made(call.func.value, names)
        if not self._maker(call.func, names) and not (builder and builder.kind == BUILDER):
            return set()
        given = (*call.args, *(keyword.value for keyword in call.keywords))
        return {id(names[n.id]) for g in given for n in ast.walk(g) if isinstance(n, ast.Name) and n.id in names}

    def _inside(self, function: ast.FunctionDef | ast.AsyncFunctionDef, outer: _Names) -> tuple[list[ast.AST], _Names]:
        arguments = function.args
        own = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
        hidden = {a.arg for a in own if a}
        nodes = list(_own(function.body))
        names = _Names({k: v for k, v in outer.items() if k not in hidden}, outer.imported | dict(_imports(nodes)))
        return nodes, self._variables(nodes, names)

    def _returned(self, function: ast.FunctionDef | ast.AsyncFunctionDef, outer: _Names) -> Made | None:
        nodes, names = self._inside(function, outer)
        # A function that hands over a graph and cleans up afterwards yields it instead.
        yields = any("contextmanager" in ast.dump(d) for d in function.decorator_list)
        for node in nodes:
            if (isinstance(node, ast.Return) or (yields and isinstance(node, ast.Yield))) and node.value:
                if made := self._made(node.value, names):
                    return made
        return None

    def _builds(self, function: ast.FunctionDef | ast.AsyncFunctionDef, outer: _Names) -> bool:
        nodes, names = self._inside(function, outer)
        return any(self._is_new_graph(n, names) for n in nodes) or any(
            self._builds(n, names) for n in nodes if isinstance(n, _FUNCTIONS)
        )

    def _builds_here(self, nodes: Iterable[ast.AST], outer: _Names) -> bool:
        nodes = list(nodes)
        names = self._variables(nodes, _Names(outer, outer.imported | dict(_imports(nodes))))
        return any(self._is_new_graph(n, names) for n in nodes)


def _own(nodes: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Everything under these nodes in the order it's written, stopping at nested functions and classes."""
    for node in nodes:
        yield node
        if not isinstance(node, _SCOPES):
            yield from _own(ast.iter_child_nodes(node))


def _runs_as_script(test: ast.expr) -> bool:
    if not isinstance(test, ast.Compare) or not isinstance(test.ops[0], ast.Eq):
        return False
    return "__name__" in (written := ast.dump(test)) and "__main__" in written


def _imports(nodes: Iterable[ast.AST]) -> Iterator[tuple[str, str]]:
    """Each imported name and where it comes from."""
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.partition(".")[0]
                yield alias.asname or top, alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                yield alias.asname or alias.name, f"{node.module}.{alias.name}"


def _name(call: ast.Call) -> str | None:
    for keyword in call.keywords:
        if keyword.arg == "name" and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
            return keyword.value.value
    return None


def _takes_nothing(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Whether gg-eval can call it: with nothing, or with the `config` that LangGraph gives a function like this."""
    arguments = function.args
    if arguments.vararg or arguments.kwarg or arguments.kwonlyargs:
        return False
    return [a.arg for a in (*arguments.posonlyargs, *arguments.args)] in ([], ["config"])
