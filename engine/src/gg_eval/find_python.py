"""Finds LangGraph graphs and Deep Agents in Python code by reading it. Nothing is imported or run.

It follows one file at a time: what a name was imported as, which variables hold a graph, and which functions return
one. It doesn't follow a graph from one file into another.
"""

import ast
import warnings
from collections.abc import Callable, Iterable, Iterator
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


# What a function calls its first argument when it expects LangGraph's config there, if it doesn't say its type.
CONFIG_NAMES = ("config", "cfg", "conf", "runnable_config")

# The classes a state is made from that add no fields of their own.
STATE_BASES = ("TypedDict", "BaseModel")

# What the code can show about a graph that gg-eval can't run.
NO_MESSAGES = "has no `messages` in its state, which is where the question goes"
BREAKPOINTS = "stops at a breakpoint, and nobody is there to continue it during an eval"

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
    line: int = 0
    """Where the code makes it."""
    cant_run: str = ""
    """Why gg-eval can't run it, when the code shows that."""
    managed: bool = False
    """Whether it's still inside the `with` that a function hands it over through."""


@dataclass
class InCode:
    name: str
    """The variable that holds the graph, or the function that returns it when called with no arguments."""
    made: Made
    also: list[str] = field(default_factory=list)
    """Other names in the file for the same graph."""


@dataclass(frozen=True)
class OutOfReach:
    line: int
    why: str
    needs_a_function: bool = True
    """Whether a function that returns the graph would let gg-eval run it."""


@dataclass
class InFile:
    agents: list[InCode] = field(default_factory=list)
    out_of_reach: list[OutOfReach] = field(default_factory=list)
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
    """What the names in one part of the file hold: graphs, and whatever was imported or is a class there."""

    def __init__(self, held: dict[str, Made], imported: dict[str, str], classes: dict[str, ast.ClassDef]) -> None:
        super().__init__(held)
        self.imported = imported
        self.classes = classes


class _Reader:
    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.factories: dict[str, Made] = {}
        # What runs when the file is imported, in the order it's written: not what only runs when it is started as a
        # script, nor what only a type checker reads.
        everywhere = _imports(_own(tree.body))
        self.scripts: list[list[ast.AST]] = []
        self.body: list[ast.stmt] = []
        for node in tree.body:
            test = node.test if isinstance(node, ast.If) else None
            if isinstance(node, ast.If) and test and _is_about(test, lambda t: _is_script_check(t, ast.Eq)):
                self.scripts.append(list(_own(node.body)))
                self.body += node.orelse
            elif isinstance(node, ast.If) and test and _is_script_check(test, ast.NotEq):
                self.body += node.body
                self.scripts.append(list(_own(node.orelse)))
            elif isinstance(node, ast.If) and test and _is_about(test, lambda t: _is_for_type_checkers(t, everywhere)):
                self.body += node.orelse
            else:
                self.body.append(node)
        self.top = list(_own(self.body))
        self.imported = _imports(self.top)
        self.classes = _classes(self.top)
        # A function whose name the file later gives to something else, or takes away, can't be called by it.
        gone: dict[str, int] = {}
        for node in self.top:
            if isinstance(node, ast.Assign | ast.AnnAssign | ast.Delete):
                gone.update({name: node.lineno for name in _names(node)})
        functions = [node for node in self.body if isinstance(node, _FUNCTIONS)]
        self.functions = [f for f in functions if gone.get(f.name, 0) < f.lineno]
        self.waited_for = {f.name for f in self.functions if isinstance(f, ast.AsyncFunctionDef)}
        # The functions that only hand back a variable of the file, and which one.
        self.hands_back: dict[str, str] = {}
        # The functions that hand over a graph through `with`, so that calling one doesn't give the graph.
        self.used_with: set[str] = set()
        # The builders that the file compiles somewhere, which are then not agents themselves.
        self.compiled: list[Made] = []

    def read(self) -> InFile:
        variables = _Names({}, self.imported, self.classes)
        # The graphs themselves and not their ids, which Python gives to a new graph once an old one is gone.
        parts: list[Made] = []
        # A function may return what another one makes, and a variable what a function returns.
        for _ in range(10):
            parts = []
            variables = self._variables(self.top, _Names({}, self.imported, self.classes), parts)
            factories = {f.name: made for f in self.functions if (made := self._returned(f, variables))}
            settled = factories == self.factories
            self.factories = factories
            if settled:
                break

        # A function that only another one calls isn't an agent of its own, unless the other one can't be run.
        runnable = [
            self.factories[f.name]
            for f in self.functions
            if f.name in self.factories and _can_be_called(f, self.imported)
        ]
        helpers = frozenset().union(*(made.via for made in (*variables.values(), *runnable)))
        # By the graph itself, since one graph can have several names.
        found: dict[int, InCode] = {}
        for name, made in variables.items():
            if same := found.get(id(made)):
                same.also.append(same.name)
                same.name = name
            else:
                found[id(made)] = InCode(name, made)
        out_of_reach = []
        for node in self.body:
            if isinstance(node, _FUNCTIONS) and node in self.functions and (made := self.factories.get(node.name)):
                if same := found.get(id(made)):
                    same.also.append(node.name)
                elif node.name in helpers:
                    continue
                elif _can_be_called(node, self.imported):
                    found[id(made)] = InCode(node.name, made)
                elif made.cant_run:
                    # A function that returns it wouldn't make this one run.
                    out_of_reach.append(OutOfReach(made.line, f"{node.name}() {made.cant_run}", False))
                else:
                    out_of_reach.append(OutOfReach(node.lineno, f"{node.name}() takes arguments"))
            elif isinstance(node, _FUNCTIONS) and (line := self._builds(node, variables)):
                out_of_reach.append(OutOfReach(line, f"inside {node.name}()"))
            elif isinstance(node, ast.ClassDef):
                methods = ((n, self._builds(n, variables)) for n in ast.walk(node) if isinstance(n, _FUNCTIONS))
                if line := self._builds_here(_own(node.body), variables):
                    out_of_reach.append(OutOfReach(line, f"inside class {node.name}"))
                elif method := next(((n, line) for n, line in methods if line), None):
                    out_of_reach.append(OutOfReach(method[1], f"inside {node.name}.{method[0].name}()"))
        if line := next((line for script in self.scripts if (line := self._builds_here(script, variables))), None):
            out_of_reach.append(OutOfReach(line, 'under `if __name__ == "__main__"`'))
        if line := self._builds_here(self.top, variables):
            out_of_reach.append(OutOfReach(line, "at the top of the file, but not in a variable of its own"))

        # A graph that was handed to another is a part of that one, such as a subgraph.
        whole = [f for f in found.values() if not any(f.made is part for part in parts)]
        agents = [f for f in whole if f.made.kind == GRAPH or f.name in self.factories]
        # A graph that is never compiled can still be run, but it's only the agent when the file has no other. One that
        # the file compiles somewhere is only the makings of that graph.
        agents = agents or [f for f in whole if not any(f.made is builder for builder in self.compiled)]
        cant_run = [OutOfReach(f.made.line, f"{f.name} {f.made.cant_run}", False) for f in agents if f.made.cant_run]
        agents = [f for f in agents if not f.made.cant_run]
        # One place is enough to say that the file has an agent.
        return InFile(agents, [] if agents else [*cant_run, *out_of_reach][:1])

    def _maker(self, function: ast.expr, names: _Names) -> tuple[str, str, str] | None:
        attributes = []
        while isinstance(function, ast.Attribute):
            attributes.append(function.attr)
            function = function.value
        if not isinstance(function, ast.Name) or function.id not in names.imported:
            return None
        module, _, name = ".".join([names.imported[function.id], *reversed(attributes)]).rpartition(".")
        package, kind, label = MAKERS.get(name, ("", "", ""))
        return (name, kind, label) if package and f"{module}.".startswith(f"{package}.") else None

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
            cant_run = NO_MESSAGES if maker[0] == "StateGraph" and _lacks_messages(value, names) else _stops(value)
            return Made(*maker[1:], name=_name(value), line=value.lineno, cant_run=cant_run)
        if isinstance(value.func, ast.Name):
            made = self.factories.get(value.func.id)
            # Calling an `async def` without waiting for it doesn't give the graph.
            if made is None or (value.func.id in self.waited_for) != waited:
                return None
            if value.func.id in self.used_with:
                # Not the graph yet. gg-eval gets that from it when a function returns it.
                return replace(made, via=made.via | {value.func.id}, managed=True)
            if (variable := self.hands_back.get(value.func.id)) in names:
                # The same graph each time, and not another one.
                return names[variable]
            return replace(made, via=made.via | {value.func.id})
        if isinstance(value.func, ast.Attribute) and (made := self._made(value.func.value, names)):
            if made.kind == BUILDER and value.func.attr == "compile":
                self.compiled.append(made)
                name, cant_run = _name(value) or made.name, made.cant_run or _stops(value)
                return replace(made, kind=GRAPH, name=name, line=value.lineno, cant_run=cant_run)
            if made.kind == BUILDER:
                # A builder's other methods return the builder.
                return made
            if value.func.attr == "with_config":
                # A graph of its own, since two of them from one graph can behave differently.
                return replace(made)
        return None

    def _is_new_graph(self, node: ast.AST, names: _Names) -> bool:
        if not isinstance(node, ast.Call):
            return False
        if maker := self._maker(node.func, names):
            return maker[1] == GRAPH
        made = self._made(node, names)
        return made is not None and made.kind == GRAPH and getattr(node.func, "attr", None) == "compile"

    def _variables(self, nodes: Iterable[ast.AST], names: _Names, parts: list[Made] | None = None) -> _Names:
        """Follows the assignments in order. `parts` collects the graphs that are handed to another one."""
        noted = set()
        for node in nodes:
            targets = _names(node) if isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr | ast.Delete) else []
            value = getattr(node, "value", None) if targets else None
            if parts is not None:
                # Before the names change, because a graph may be handed to the one that takes over its name.
                for call in ast.walk(value) if value else [node]:
                    if isinstance(call, ast.Call) and id(call) not in noted:
                        noted.add(id(call))
                        parts += self._handed_over(call, names)
            made = self._made(value, names) if value else None
            for target in targets:
                if made and not made.managed:
                    names[target] = made
                else:
                    names.pop(target, None)
        return names

    def _handed_over(self, call: ast.Call, names: _Names) -> list[Made]:
        builder = isinstance(call.func, ast.Attribute) and self._made(call.func.value, names)
        if not self._maker(call.func, names) and not (builder and builder.kind == BUILDER):
            return []
        given = (*call.args, *(keyword.value for keyword in call.keywords))
        return [names[n.id] for g in given for n in ast.walk(g) if isinstance(n, ast.Name) and n.id in names]

    def _inside(self, function: ast.FunctionDef | ast.AsyncFunctionDef, outer: _Names) -> tuple[list[ast.AST], _Names]:
        arguments = function.args
        own = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
        hidden = {a.arg for a in own if a}
        nodes = list(_own(function.body))
        held = {k: v for k, v in outer.items() if k not in hidden}
        names = _Names(held, _imports(nodes, outer.imported), outer.classes | _classes(nodes))
        return nodes, self._variables(nodes, names)

    def _returned(self, function: ast.FunctionDef | ast.AsyncFunctionDef, outer: _Names) -> Made | None:
        nodes, names = self._inside(function, outer)
        # A function that hands over a graph and cleans up afterwards yields it instead.
        decorators = [names.imported.get(getattr(d, "id", ""), "") + ast.dump(d) for d in function.decorator_list]
        yields = any("contextmanager" in decorator for decorator in decorators)
        for node in nodes:
            if (isinstance(node, ast.Return) or (yields and isinstance(node, ast.Yield))) and node.value:
                if made := self._made(node.value, names):
                    if yields:
                        self.used_with.add(function.name)
                    elif variable := next((name for name, held in outer.items() if held is made), None):
                        self.hands_back[function.name] = variable
                    return made
        return None

    def _builds(self, function: ast.FunctionDef | ast.AsyncFunctionDef, outer: _Names) -> int | None:
        """The line where the function makes a graph that it doesn't return."""
        nodes, names = self._inside(function, outer)
        inner = (self._builds(n, names) for n in nodes if isinstance(n, _FUNCTIONS))
        return self._first_new_graph(nodes, names) or next((line for line in inner if line), None)

    def _builds_here(self, nodes: Iterable[ast.AST], outer: _Names) -> int | None:
        nodes = list(nodes)
        names = _Names(outer, _imports(nodes, outer.imported), outer.classes | _classes(nodes))
        return self._first_new_graph(nodes, self._variables(nodes, names))

    def _first_new_graph(self, nodes: Iterable[ast.AST], names: _Names) -> int | None:
        return next((n.lineno for n in nodes if isinstance(n, ast.Call) and self._is_new_graph(n, names)), None)


def _own(nodes: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Everything under these nodes in the order it's written, stopping at nested functions and classes."""
    for node in nodes:
        yield node
        if not isinstance(node, _SCOPES):
            yield from _own(ast.iter_child_nodes(node))


def _is_about(test: ast.expr, check: Callable[[ast.expr], bool]) -> bool:
    """Whether an `if` only goes ahead when `check` holds, alone or with `and`."""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return any(_is_about(value, check) for value in test.values)
    return check(test)


def _is_script_check(test: ast.expr, how: type[ast.cmpop]) -> bool:
    """Whether it compares `__name__` with "__main__", with `==` or with `!=`."""
    if not isinstance(test, ast.Compare) or not isinstance(test.ops[0], how):
        return False
    return "__name__" in (written := ast.dump(test)) and "__main__" in written


def _names(node: ast.AST) -> list[str]:
    """The plain names that a statement gives a value to or takes away, also when several are written as one."""
    targets = getattr(node, "targets", None) or [getattr(node, "target", None)]
    spread = [e for target in targets for e in (target.elts if isinstance(target, ast.Tuple | ast.List) else [target])]
    return [target.id for target in spread if isinstance(target, ast.Name)]


def _is_for_type_checkers(test: ast.expr, imported: dict[str, str]) -> bool:
    name = test.attr if isinstance(test, ast.Attribute) else getattr(test, "id", "")
    return imported.get(name, name).endswith("TYPE_CHECKING")


def _imports(nodes: Iterable[ast.AST], outer: dict[str, str] | None = None) -> dict[str, str]:
    """Each imported name and where it comes from, until the code gives the name to a function or class of its own."""
    imported = dict(outer or {})
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.partition(".")[0]
                imported[alias.asname or top] = alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                imported[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            imported.pop(node.name, None)
    return imported


def _name(call: ast.Call) -> str | None:
    for keyword in call.keywords:
        if keyword.arg == "name" and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
            return keyword.value.value
    return None


def _classes(nodes: Iterable[ast.AST]) -> dict[str, ast.ClassDef]:
    return {node.name: node for node in nodes if isinstance(node, ast.ClassDef)}


def _lacks_messages(call: ast.Call, names: _Names) -> bool:
    """Whether the code shows that a StateGraph has no `messages` to take the question, or to give the answer back."""

    def given(*keys: str) -> ast.expr | None:
        return next((keyword.value for keyword in call.keywords if keyword.arg in keys), None)

    known: dict[str, set[str] | None] = {}

    def lacks(schema: ast.expr | None) -> bool:
        fields = _fields(schema.id, names, known) if isinstance(schema, ast.Name) else None
        return fields is not None and "messages" not in fields

    state = given("state_schema") or (call.args[0] if call.args else None)
    takes, returns = given("input", "input_schema"), given("output", "output_schema")
    # The question can go into any of them. The answer comes back from the last, or from the state.
    return all(lacks(schema) for schema in (state, takes, returns) if schema) and bool(state) or lacks(returns or state)


def _fields(name: str, names: _Names, known: dict[str, set[str] | None]) -> set[str] | None:
    """The fields of a class in this file, or None when some of them come from somewhere else."""
    if name in known or name not in names.classes:
        return known.get(name)
    # Until it's worked out, which also stops at a class that is made from itself.
    known[name] = None
    node = names.classes[name]
    fields = {n.target.id for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
    for base in node.bases:
        called = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")
        if names.imported.get(called, called).rpartition(".")[2] in STATE_BASES:
            continue
        inherited = _fields(base.id, names, known) if isinstance(base, ast.Name) else None
        if inherited is None:
            return None
        fields |= inherited
    known[name] = fields
    return fields


def _stops(call: ast.Call) -> str:
    for keyword in call.keywords:
        value = keyword.value
        # Only when the code spells them out. A variable may hold none.
        spelled_out = value.elts if isinstance(value, ast.List | ast.Tuple | ast.Set) else None
        named = spelled_out or (isinstance(value, ast.Constant) and value.value)
        if keyword.arg in ("interrupt_before", "interrupt_after") and named:
            return BREAKPOINTS
    return ""


def _can_be_called(function: ast.FunctionDef | ast.AsyncFunctionDef, imported: dict[str, str]) -> bool:
    """Whether the call gg-eval makes fits it: with nothing, or with the `config` that LangGraph gives a function."""
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    rest_can_be_left_out = len(positional) - len(arguments.defaults) <= 1 and None not in arguments.kw_defaults
    if not positional:
        # It gets `config` as soon as it takes anything at all, so it needs somewhere to put it.
        takes_anything = arguments.vararg or arguments.kwarg or arguments.kwonlyargs
        return not takes_anything or bool(arguments.vararg and rest_can_be_left_out)
    first = positional[0]
    kind = first.annotation.attr if isinstance(first.annotation, ast.Attribute) else getattr(first.annotation, "id", "")
    is_config = first.arg in CONFIG_NAMES or imported.get(kind, kind).endswith("RunnableConfig")
    return is_config and rest_can_be_left_out
