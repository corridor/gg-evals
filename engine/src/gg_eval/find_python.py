"""Finds LangGraph graphs and Deep Agents in Python code by reading it. Nothing is imported or run.

It follows one file at a time: what a name was imported as, which variables hold a graph, and which functions return
one. It doesn't follow a graph from one file into another.
"""

import ast
import warnings
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from itertools import takewhile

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
_Function = ast.FunctionDef | ast.AsyncFunctionDef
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
    empty: bool = False
    """Whether it's a StateGraph in a file that never adds a node to one."""


@dataclass
class InCode:
    name: str
    """The variable that holds the graph, or the function that returns it when called with no arguments."""
    made: Made
    also: list[str] = field(default_factory=list)
    """Other names in the file for the same graph."""
    packages: int = 0
    """How many of the folders above the file its relative imports reach into, as `from ..models` reaches two."""
    imports: frozenset[str] = frozenset()
    """The modules it imports by name, each by the first part of the name."""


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
    return _Reader(_parse(source)).read()


def defines(source: bytes, name: str) -> bool:
    """Whether importing a file could give `name` a value, as far as its code shows. Raises as `read` does."""
    tree = _parse(source)
    top = list(_own(tree.body))
    everything = list(ast.walk(tree))
    # Ways to give a name a value that don't spell the name out.
    stars = any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in top)
    indirect = any(isinstance(n, ast.Name) and n.id in ("globals", "vars", "setattr", "exec") for n in everything)
    from_a_function = any(isinstance(n, ast.Global) and name in n.names for n in everything)
    bound = {bound for node in top for bound, _ in _bindings(node)}
    return stars or indirect or from_a_function or bool(bound & {name, "__getattr__"})


def _parse(source: bytes) -> ast.Module:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
        # Some of what Python refuses is only found here, such as a `return` outside a function. Nothing is run.
        compile(source, "<the file>", "exec", dont_inherit=True)
    return tree


class _Names(dict[str, Made]):
    """What the names in one part of the file hold: graphs, and whatever was imported or is a class there."""

    def __init__(
        self, held: dict[str, Made], imported: dict[str, str], classes: dict[str, ast.AST], later: bool = False
    ) -> None:
        super().__init__(held)
        self.imported = imported
        self.classes = classes
        self.later = later
        """Whether this part runs once the whole file has, as a function's body does."""


class _Guards(ast.NodeTransformer):
    """Takes out what doesn't run when the file is imported: what only runs when it is started as a script, and what
    only a type checker reads. This holds inside functions as well."""

    def __init__(self, imported: dict[str, str]) -> None:
        self.imported = imported
        self.scripts: list[list[ast.AST]] = []
        self.depth = 0

    def _scope(self, node: ast.AST) -> ast.AST:
        self.depth += 1
        self.generic_visit(node)
        self.depth -= 1
        return node

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = visit_Lambda = _scope

    def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
        self.generic_visit(node)
        test = node.test
        for_type_checkers = lambda t: _is_for_type_checkers(t, self.imported)  # noqa: E731
        if _is_about(test, lambda t: _is_script_check(t, ast.Eq)):
            return self._script(node.body, node.orelse)
        if _is_script_check(test, ast.NotEq):
            return self._script(node.orelse, node.body)
        if _is_about(test, for_type_checkers):
            return node.orelse
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and for_type_checkers(test.operand):
            return node.body
        return node

    def _script(self, script: list[ast.stmt], rest: list[ast.stmt]) -> list[ast.stmt]:
        if not self.depth:
            self.scripts.append(list(_own(script)))
        return rest


class _Reader:
    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        # What each function of the file returns, when that is a graph.
        self.factories: dict[_Function, Made] = {}
        guards = _Guards(_imports(_own(tree.body)))
        # What runs when the file is imported, in the order it's written.
        self.body: list[ast.stmt] = guards.visit(tree).body
        self.scripts = guards.scripts
        self.top = list(_own(self.body))
        self.imported = _imports(self.top)
        self.classes = _classes(self.top)
        # Everything that gives each name a value or takes it away, in order.
        self.bound: dict[str, list[ast.AST]] = {}
        for node in self.top:
            for name, _ in _bindings(node):
                self.bound.setdefault(name, []).append(node)
        self.defined = [node for node in self.body if isinstance(node, _FUNCTIONS)]
        # A function whose name the file later gives to something else, or takes away, can't be called by it.
        self.functions = [f for f in self.defined if self._function(f.name) is f]
        # Every value the file gives each plain name, anywhere in it.
        self.given: dict[str, list[ast.expr]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.given.setdefault(target.id, []).append(node.value)
        attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
        self.adds_nodes = bool(attributes & {"add_node", "add_sequence"})
        # The functions that only hand back a variable of the file, and which one.
        self.hands_back: dict[_Function, str] = {}
        # The functions that hand over a graph through `with`, so that calling one doesn't give the graph.
        self.used_with: set[_Function] = set()
        # The builders that the file compiles somewhere, which are then not agents themselves.
        self.compiled: list[Made] = []

    def _function(self, name: str, before: int | None = None) -> _Function | None:
        """The function that a name stands for at a line of the file, or once all of it has run."""
        last = None
        for node in self.bound.get(name, ()):
            if before is not None and getattr(node, "lineno", 0) >= before:
                break
            last = node
        return last if isinstance(last, _FUNCTIONS) and last in self.defined else None

    def read(self) -> InFile:
        variables = _Names({}, self.imported, self.classes)
        # The graphs themselves and not their ids, which Python gives to a new graph once an old one is gone.
        parts: list[Made] = []
        # A function may return what another one makes, and a variable what a function returns.
        for _ in range(10):
            parts = []
            variables = self._variables(self.top, _Names({}, self.imported, self.classes), parts)
            factories = {f: made for f in self.defined if (made := self._returned(f, variables))}
            settled = factories == self.factories
            self.factories = factories
            if settled:
                break

        # A function that only another one calls isn't an agent of its own, unless the other one can't be run.
        runnable = [self.factories[f] for f in self.functions if f in self.factories and self._fits(f)]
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
            if isinstance(node, _FUNCTIONS) and node not in self.functions:
                # Nothing can call it by the time the file has been imported.
                continue
            if isinstance(node, _FUNCTIONS) and (made := self.factories.get(node)):
                if same := found.get(id(made)):
                    same.also.append(node.name)
                elif node.name in helpers:
                    continue
                elif self._fits(node):
                    found[id(made)] = InCode(node.name, made)
                elif made.cant_run:
                    # A function that returns it wouldn't make this one run.
                    out_of_reach.append(OutOfReach(made.line, f"{node.name}() {made.cant_run}", False))
                else:
                    out_of_reach.append(OutOfReach(node.lineno, f"{node.name}() takes arguments"))
            elif isinstance(node, _FUNCTIONS) and (built := self._builds(node, variables)):
                out_of_reach.append(_out_of_reach(built, f"inside {node.name}()"))
            elif isinstance(node, ast.ClassDef):
                methods = ((n, self._builds(n, variables)) for n in ast.walk(node) if isinstance(n, _FUNCTIONS))
                if built := self._builds_here(_own(node.body), variables):
                    out_of_reach.append(_out_of_reach(built, f"inside class {node.name}"))
                elif method := next(((n, built) for n, built in methods if built), None):
                    out_of_reach.append(_out_of_reach(method[1], f"inside {node.name}.{method[0].name}()"))
        # Compiling a finished builder there doesn't make it any less of one when the file is imported.
        compiled = list(self.compiled)
        scripts = [self._builds_here(script, variables) for script in self.scripts]
        if not any(self._adds_to_a_builder(script, variables) for script in self.scripts):
            self.compiled = compiled
        if built := next((built for built in scripts if built), None):
            out_of_reach.append(_out_of_reach(built, 'under `if __name__ == "__main__"`'))
        if built := self._builds_here(self.top, variables):
            out_of_reach.append(_out_of_reach(built, "at the top of the file, but not in a variable of its own"))

        # A graph that was handed to another is a part of that one, such as a subgraph.
        whole = [f for f in found.values() if not any(f.made is part for part in parts)]
        returned = {f.name for f in self.functions}
        agents = [f for f in whole if f.made.kind == GRAPH or f.name in returned]
        # A graph that is never compiled can still be run, but it's only the agent when the file has no other. One that
        # the file compiles somewhere is only the makings of that graph.
        agents = agents or [f for f in whole if not any(f.made is builder for builder in self.compiled)]
        cant_run = [OutOfReach(f.made.line, f"{f.name} {f.made.cant_run}", False) for f in agents if f.made.cant_run]
        # Nor can a StateGraph be run that nothing adds a node to, and one file is all that is read.
        agents = [f for f in agents if not f.made.cant_run and not (f.made.empty and f.made.kind == BUILDER)]
        # Only the imports that are sure to run before gg-eval has the agent: the ones that the file makes outright, and
        # the ones a function starts with when it is the agent. Without them the agent can't have loaded before. A file
        # that sees to its own package or to where Python looks may have, so its imports aren't counted.
        sees_to_itself = any(_sets_up_imports(node) for node in ast.walk(self.tree))
        for agent in agents:
            function = self._function(agent.name)
            first = takewhile(
                lambda node: isinstance(node, ast.Import | ast.ImportFrom | ast.Expr), function.body if function else []
            )
            packages, agent.imports = _imported([*self.tree.body, *first])
            agent.packages = 0 if sees_to_itself else packages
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
            state_graph = maker[0] == "StateGraph"
            cant_run = NO_MESSAGES if state_graph and _lacks_messages(value, names) else _stops(value, self.given)
            empty = state_graph and not self.adds_nodes
            return Made(*maker[1:], name=_name(value), line=value.lineno, cant_run=cant_run, empty=empty)
        if isinstance(value.func, ast.Name):
            function = self._function(value.func.id, None if names.later else value.lineno)
            made = self.factories.get(function) if function else None
            # Calling an `async def` without waiting for it doesn't give the graph.
            if made is None or function is None or isinstance(function, ast.AsyncFunctionDef) != waited:
                return None
            if not (value.args or value.keywords) and _needs_arguments(function):
                return None
            if function in self.used_with:
                # Not the graph yet. gg-eval gets that from it when a function returns it.
                return replace(made, via=made.via | {function.name}, managed=True)
            if (variable := self.hands_back.get(function)) in names:
                # The same graph each time, and not another one.
                return names[variable]
            return replace(made, via=made.via | {function.name})
        if isinstance(value.func, ast.Attribute) and (made := self._made(value.func.value, names)):
            if made.kind == BUILDER and value.func.attr == "compile":
                self.compiled.append(made)
                name, cant_run = _name(value) or made.name, made.cant_run or _stops(value, self.given)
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
            bindings = _bindings(node)
            value = getattr(node, "value", None) if any(given for _, given in bindings) else None
            if parts is not None:
                # Before the names change, because a graph may be handed to the one that takes over its name.
                for call in ast.walk(value) if value else [node]:
                    if isinstance(call, ast.Call) and id(call) not in noted:
                        noted.add(id(call))
                        parts += self._handed_over(call, names)
            # All of them before any name changes, and once each, so that `a = b = make()` is one graph.
            made = {id(given): self._made(given, names) for _, given in bindings if given}
            for name, given in bindings:
                graph = made.get(id(given))
                if graph and not graph.managed:
                    names[name] = graph
                else:
                    names.pop(name, None)
        return names

    def _handed_over(self, call: ast.Call, names: _Names) -> list[Made]:
        builder = isinstance(call.func, ast.Attribute) and self._made(call.func.value, names)
        if not self._maker(call.func, names) and not (builder and builder.kind == BUILDER):
            return []
        given = (*call.args, *(keyword.value for keyword in call.keywords))
        return [names[n.id] for g in given for n in ast.walk(g) if isinstance(n, ast.Name) and n.id in names]

    def _inside(self, function: _Function, outer: _Names) -> tuple[list[ast.AST], _Names]:
        arguments = function.args
        own = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
        hidden = {a.arg for a in own if a}
        nodes = list(_own(function.body))
        held = {k: v for k, v in outer.items() if k not in hidden}
        names = _Names(held, _imports(nodes, outer.imported), outer.classes | _classes(nodes), later=True)
        return nodes, self._variables(nodes, names)

    def _returned(self, function: _Function, outer: _Names) -> Made | None:
        nodes, names = self._inside(function, outer)
        # A function that hands over a graph and cleans up afterwards yields it instead.
        decorators = [names.imported.get(getattr(d, "id", ""), "") + ast.dump(d) for d in function.decorator_list]
        yields = any("contextmanager" in decorator for decorator in decorators)
        for node in nodes:
            if (isinstance(node, ast.Return) or (yields and isinstance(node, ast.Yield))) and node.value:
                if made := self._made(node.value, names):
                    if yields:
                        self.used_with.add(function)
                    elif variable := next((name for name, held in outer.items() if held is made), None):
                        self.hands_back[function] = variable
                    return made
        return None

    def _adds_to_a_builder(self, nodes: Iterable[ast.AST], names: _Names) -> bool:
        for node in nodes:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr != "compile":
                made = self._made(node.func.value, names)
                if made and made.kind == BUILDER:
                    return True
        return False

    def _fits(self, function: _Function) -> bool:
        return _can_be_called(function, self.imported)

    def _builds(self, function: _Function, outer: _Names) -> tuple[int, str] | None:
        """Where the function makes a graph, and why gg-eval couldn't run that one, if the code shows it."""
        nodes, names = self._inside(function, outer)
        inner = (self._builds(n, names) for n in nodes if isinstance(n, _FUNCTIONS))
        return self._first_new_graph(nodes, names) or next((built for built in inner if built), None)

    def _builds_here(self, nodes: Iterable[ast.AST], outer: _Names) -> tuple[int, str] | None:
        nodes = list(nodes)
        names = _Names(outer, _imports(nodes, outer.imported), outer.classes | _classes(nodes))
        return self._first_new_graph(nodes, self._variables(nodes, names))

    def _first_new_graph(self, nodes: Iterable[ast.AST], names: _Names) -> tuple[int, str] | None:
        for node in nodes:
            if isinstance(node, ast.Call) and self._is_new_graph(node, names):
                made = self._made(node, names)
                return node.lineno, made.cant_run if made else ""
        return None


def _out_of_reach(built: tuple[int, str], where: str) -> OutOfReach:
    line, cant_run = built
    # A function that returns it wouldn't make that one run.
    return OutOfReach(line, f"{where}, and it {cant_run}" if cant_run else where, not cant_run)


def _sets_up_imports(node: ast.AST) -> bool:
    """Whether this is a name that a file uses to say which package it's in, or where Python is to look."""
    if isinstance(node, ast.Name):
        return node.id in ("__package__", "__spec__", "__path__")
    if isinstance(node, ast.Attribute):
        return isinstance(node.value, ast.Name) and node.value.id == "sys" and node.attr in ("path", "modules")
    if isinstance(node, ast.ImportFrom):
        return node.module == "sys" and any(alias.name in ("path", "modules", "*") for alias in node.names)
    return False


def _imported(statements: Iterable[ast.stmt]) -> tuple[int, frozenset[str]]:
    """How far up the relative imports among these statements reach, and the modules imported by name."""
    relative = [node.level for node in statements if isinstance(node, ast.ImportFrom)]
    names = {node.module for node in statements if isinstance(node, ast.ImportFrom) and node.module and not node.level}
    names |= {alias.name for node in statements if isinstance(node, ast.Import) for alias in node.names}
    return max(relative, default=0), frozenset(name.partition(".")[0] for name in names)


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


def _bindings(node: ast.AST) -> list[tuple[str, ast.expr | None]]:
    """Each plain name that a statement gives a value to or takes away, with the value when the code spells it out."""
    if isinstance(node, ast.Assign | ast.NamedExpr) or (isinstance(node, ast.AnnAssign) and node.value):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return [pair for target in targets for pair in _spread(target, node.value)]
    if isinstance(node, ast.Delete):
        return [pair for target in node.targets for pair in _spread(target, None)]
    if isinstance(node, ast.Import | ast.ImportFrom):
        return [(alias.asname or alias.name.partition(".")[0], None) for alias in node.names]
    if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
        return [(node.name, None)]
    if isinstance(node, ast.For | ast.AsyncFor):
        return _spread(node.target, None)
    if isinstance(node, ast.With | ast.AsyncWith):
        return [pair for item in node.items if item.optional_vars for pair in _spread(item.optional_vars, None)]
    if isinstance(node, ast.ExceptHandler) and node.name:
        return [(node.name, None)]
    return []


def _spread(target: ast.expr, value: ast.expr | None) -> list[tuple[str, ast.expr | None]]:
    """The names in what is assigned to, each with its own value when `a, b = x, y` shows which is which."""
    if isinstance(target, ast.Name):
        return [(target.id, value)]
    if isinstance(target, ast.Starred):
        return _spread(target.value, None)
    if not isinstance(target, ast.Tuple | ast.List):
        return []
    values: list[ast.expr | None] = [None] * len(target.elts)
    if isinstance(value, ast.Tuple | ast.List) and len(value.elts) == len(target.elts):
        if not any(isinstance(e, ast.Starred) for e in (*target.elts, *value.elts)):
            values = list(value.elts)
    return [pair for inner, given in zip(target.elts, values, strict=True) for pair in _spread(inner, given)]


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


def _classes(nodes: Iterable[ast.AST]) -> dict[str, ast.AST]:
    """The classes, and the states made by calling TypedDict, as in `State = TypedDict("State", {...})`."""
    classes: dict[str, ast.AST] = {}
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            classes[node.name] = node
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            classes.update({target.id: node.value for target in node.targets if isinstance(target, ast.Name)})
    return classes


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
    if isinstance(node, ast.Call):
        known[name] = _fields_in_call(node, names)
        return known[name]
    assert isinstance(node, ast.ClassDef)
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


def _fields_in_call(call: ast.Call, names: _Names) -> set[str] | None:
    """The fields of `TypedDict("State", {"topic": str})`, or None when the call is something else."""
    called = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
    if not names.imported.get(called, called).endswith("TypedDict") or len(call.args) != 2:
        return None
    fields = call.args[1]
    if not isinstance(fields, ast.Dict) or not all(isinstance(key, ast.Constant) for key in fields.keys):
        return None
    return {key.value for key in fields.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)}


def _stops(call: ast.Call, given: dict[str, list[ast.expr]]) -> str:
    def names_some(value: ast.expr) -> bool:
        # Only when the code spells them out. `*others` may add none.
        if isinstance(value, ast.List | ast.Tuple | ast.Set):
            return any(not isinstance(e, ast.Starred) for e in value.elts)
        return isinstance(value, ast.Constant) and bool(value.value)

    for keyword in call.keywords:
        value = keyword.value
        # A variable counts when everything the file ever gives it does.
        values = given.get(value.id, []) if isinstance(value, ast.Name) else [value]
        if keyword.arg in ("interrupt_before", "interrupt_after") and values and all(map(names_some, values)):
            return BREAKPOINTS
    return ""


def _needs_arguments(function: _Function) -> bool:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    return len(positional) > len(arguments.defaults) or None in arguments.kw_defaults


def _can_be_called(function: _Function, imported: dict[str, str]) -> bool:
    """Whether the call gg-eval makes fits it: with nothing, or with the `config` that LangGraph gives a function."""
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    rest_can_be_left_out = len(positional) - len(arguments.defaults) <= 1 and None not in arguments.kw_defaults
    if not positional:
        # It gets `config` as soon as it takes anything at all, so it needs somewhere to put it.
        takes_anything = arguments.vararg or arguments.kwarg or arguments.kwonlyargs
        return not takes_anything or bool(arguments.vararg and rest_can_be_left_out)
    first = positional[0]
    return (first.arg in CONFIG_NAMES or _is_config(first.annotation, imported)) and rest_can_be_left_out


def _is_config(annotation: ast.expr | None, imported: dict[str, str]) -> bool:
    """Whether a type is LangGraph's config, also as `RunnableConfig | None`, `Optional[...]` or in quotes."""
    for node in ast.walk(annotation) if annotation else ():
        kind = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")
        written = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""
        if imported.get(kind, kind).endswith("RunnableConfig") or "RunnableConfig" in written:
            return True
    return False
