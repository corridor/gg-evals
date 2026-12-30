"""Finds LangGraph graphs and Deep Agents in Python code by reading it. Nothing is imported or run.

It follows one file at a time: what a name was imported as, which variables hold a graph, and which functions and
classes give one. It doesn't follow a graph from one file into another. It does look up what a file imports to see
whether a graph can answer in an eval: the class of its state, and whether one of its functions asks a person.
"""

import ast
import copy
import warnings
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import chain, takewhile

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
ASKS_A_PERSON = "may stop to ask a person, and nobody is there to answer during an eval"

STOPS_FOR_A_PERSON = ("langgraph.types.interrupt", "langchain.agents.middleware.HumanInTheLoopMiddleware")

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_Function = ast.FunctionDef | ast.AsyncFunctionDef
_SCOPES = (*_FUNCTIONS, ast.ClassDef, ast.Lambda)
_NAMED = (ast.Name, ast.Attribute)
# The statements that run and go on to the next.
_ONE_AFTER_ANOTHER = (
    *(ast.Import, ast.ImportFrom, ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Return),
    *(*_FUNCTIONS, ast.ClassDef),
)

Look = Callable[[str], "tuple[File, str] | None"]
"""Finds what a file imports, by its name as `_imports` gives it: the repository's file that it leads to, and what it's
called there. None for what isn't the repository's own."""


def _nowhere(_name: str) -> None:
    return None


class File:
    """A file of the repository, read once something in it is asked about."""

    def __init__(self, source: Callable[[], bytes], look: Look = _nowhere) -> None:
        self.source = source
        self.look = look
        self.asks: dict[tuple[str, bool], bool] = {}
        """What `_import_asks` found out about each name asked for. It's kept, as many files can import the same one."""

    @cached_property
    def reader(self) -> "_Reader | None":
        try:
            return _Reader(_parse(self.source()), self.look)
        except (OSError, SyntaxError, ValueError, RecursionError):
            return None

    def forget(self) -> None:
        """Lets go of what was read, which takes about a hundred times the file's size. It's read again when needed."""
        self.__dict__.pop("reader", None)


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
class _Part:
    """A statement of a file, or one name that the file imports."""

    names: set[str]
    """What it gives a value to."""
    uses: set[str]
    acts_on: set[str]
    """What it may change without giving it a value, as `builder.add_node(...)` and `tools.append(...)` do."""
    asks: bool
    """Whether it may stop to ask a person."""


@dataclass
class InCode:
    name: str
    """The variable that holds the graph, or the function that returns it when called with no arguments. Or either of a
    class that can be made with none, as in `Bot.graph`."""
    made: Made
    also: list[str] = field(default_factory=list)
    """Other names in the file for the same graph."""
    packages: int = 0
    """How many of the folders above the file its relative imports reach into, as `from ..models` reaches two."""
    imports: frozenset[str] = frozenset()
    """The modules it imports by name, each by the first part of the name."""
    asks_a_person: bool = False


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


def read(source: bytes, look: Look = _nowhere) -> InFile:
    """Raises SyntaxError, ValueError or RecursionError for a file that Python can't parse."""
    return _Reader(_parse(source), look).read()


def cant_answer(file: File, name: str) -> str:
    """Why the graph that a file has by a name wouldn't answer in an eval, as far as the code shows, or nothing."""
    try:
        found = _follow(name, lambda _: (file, name))
        return found[0].cant_answer(found[1]) if found else ""
    except RecursionError:
        return ""


def defines(source: bytes, name: str) -> bool:
    """Whether importing a file could give `name` a value, as far as its code shows. Raises as `read` does."""
    tree = _parse(source)
    # Of `Bot.graph`, only the class is looked for.
    name = name.partition(".")[0]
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
        self,
        held: dict[str, Made],
        imported: dict[str, str],
        classes: dict[str, ast.AST],
        look: Look,
        later: bool = False,
    ) -> None:
        super().__init__(held)
        self.imported = imported
        self.classes = classes
        self.look = look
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
    def __init__(
        self, tree: ast.Module, look: Look = _nowhere, starts: dict[str, list[ast.stmt]] | None = None
    ) -> None:
        self.tree = tree
        self.look = look
        self.starts = starts
        """What making each class runs, when the file's classes have been laid open in it. See `_laid_open`."""
        # What each function of the file returns, when that is a graph.
        self.factories: dict[_Function, Made] = {}
        guards = _Guards(_imports(_own(tree.body)))
        # What runs when the file is imported, in the order it's written.
        self.body: list[ast.stmt] = guards.visit(tree).body
        self.scripts = guards.scripts
        self.top = list(_own(self.body))
        self.imported = _imports(self.top)
        self.classes = _classes(self.top)
        self.names = _Names({}, self.imported, self.classes, look)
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

    def _held(self) -> tuple[_Names, list[Made]]:
        """The graphs that the file's variables hold, and those handed to another graph. Fills in `factories`."""
        variables = self.names
        # The graphs themselves and not their ids, which Python gives to a new graph once an old one is gone.
        parts: list[Made] = []
        # A function may return what another one makes, and a variable what a function returns.
        for _ in range(10):
            parts = []
            variables = self._variables(self.top, _Names({}, self.imported, self.classes, self.look), parts)
            factories = {f: made for f in self.defined if (made := self._returned(f, variables))}
            settled = factories == self.factories
            self.factories = factories
            if settled:
                break
        return variables, parts

    def read(self) -> InFile:
        variables, parts = self._held()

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
        if not agents and self.starts is None:
            agents = self._in_classes()
        elif agents:
            self._describe(agents, variables)
        # One place is enough to say that the file has an agent.
        return InFile(agents, [] if agents else [*cant_run, *out_of_reach][:1])

    def _describe(self, agents: list[InCode], variables: _Names) -> None:
        # Only the imports that are sure to run before gg-eval has the agent: the ones that the file makes outright, and
        # the ones a function starts with when it is the agent or gives it. Without them the agent can't have loaded
        # before. A file that sees to its own package or to where Python looks may have, so its imports aren't counted.
        sees_to_itself = any(_sets_up_imports(node) for node in ast.walk(self.tree))
        starts = self.starts or {}
        later = {id(node) for start in starts.values() for node in start}
        top = [node for node in self.tree.body if id(node) not in later]
        packages, imports = _imported(top)
        called = _called(top)
        asking = self._asking([agent.name for agent in agents], variables)
        for agent in agents:
            making = starts.get(agent.name.partition(".")[0], [])
            first = self._first(agent, called | _called(making))
            more, named = _imported([*making, *first])
            agent.imports = imports | named
            agent.packages = 0 if sees_to_itself else max(packages, more)
            agent.asks_a_person = agent.name in asking

    def _first(self, agent: InCode, called: set[str]) -> list[ast.stmt]:
        """The first statements of the function that the agent is, and of those that it comes out of. `called` has the
        functions that are sure to be called before."""
        first, seen, left = [], set(), [agent.name, *(called & agent.made.via)]
        while left:
            if (name := left.pop()) in seen or not (function := self._function(name)):
                continue
            seen.add(name)
            start = list(takewhile(lambda node: isinstance(node, _ONE_AFTER_ANOTHER), function.body))
            first += start
            left += _called(start) & agent.made.via
        return first

    def _in_classes(self) -> list[InCode]:
        """The graphs that a class of the file gives once it's made, when that takes no arguments."""
        # All of them in one more reading of the file, and not one each.
        body, starts = [*self.body], {}
        for node in self.body:
            if isinstance(node, ast.ClassDef) and self.scope(node.name) is node and (open_ := self._laid_open(node)):
                members, starts[node.name] = open_
                body += members
        if not starts:
            return []
        body += chain.from_iterable(starts.values())
        found = []
        for agent in _Reader(ast.Module(body, []), self.look, starts=starts).read().agents:
            # `Bot.graph`, and not a name of the file or, as `Bot.__init__.graph`, of what only runs as it's made.
            if own := [name for name in (agent.name, *agent.also) if name.count(".") == 1]:
                found.append(replace(agent, name=own[0], also=own[1:]))
        return found

    def _laid_open(self, node: ast.ClassDef) -> tuple[list[ast.stmt], list[ast.stmt]] | None:
        """What the class has, as if it were the file's own: its methods are functions called `Bot.method`, and what it
        keeps in `self.graph` is in a variable `Bot.graph`. And what making one runs, to come after the rest of the
        file. None when it can't be made without arguments, or the code doesn't show that."""
        if node.decorator_list or node.keywords or any(getattr(base, "id", "") != "object" for base in node.bases):
            return None
        inside = [_Private(node.name).visit(copy.deepcopy(n)) for n in node.body]
        methods = [n for n in inside if isinstance(n, _FUNCTIONS)]
        start = next((m for m in methods if m.name == "__init__"), None)
        if any(m.name == "__new__" for m in methods) or (start and start.decorator_list):
            return None
        prefix = f"{node.name}."
        for method in methods:
            first = [*method.args.posonlyargs, *method.args.args][:1]
            if first and not any(getattr(d, "id", "") == "staticmethod" for d in method.decorator_list):
                (method.args.posonlyargs or method.args.args).pop(0)
                _Prefixed(prefix, me=first[0].arg).visit(method)
            method.name = prefix + method.name
        begins: list[ast.stmt] = []
        if start:
            if _needs_arguments(start):
                return None
            given = [*start.args.posonlyargs, *start.args.args]
            defaults = dict(zip(reversed(given), reversed(start.args.defaults), strict=False))
            defaults |= {a: d for a, d in zip(start.args.kwonlyargs, start.args.kw_defaults, strict=True) if d}
            local = f"{start.name}."
            begins = [
                ast.Assign([ast.Name(local + a.arg, ast.Store())], d, lineno=start.lineno) for a, d in defaults.items()
            ]
            # Its own names are kept apart from the file's, and from those of other classes.
            arguments = {a.arg for a in ast.walk(start.args) if isinstance(a, ast.arg)}
            own = _Prefixed(local, arguments | _given_names(start.body))
            begins += [own.visit(n) for n in start.body]
            # It runs once the whole file has, so after every function in it is there.
            end = max(n.end_lineno or 0 for n in self.tree.body)
            for statement in begins:
                ast.increment_lineno(statement, end)
        rest = [n for n in inside if not isinstance(n, _FUNCTIONS)]
        kept = _Prefixed(prefix, _given_names(rest))
        return [*(kept.visit(n) for n in rest), *(m for m in methods if m is not start)], begins

    def _asking(self, names: Collection[str], variables: _Names) -> set[str]:
        """Which of these graphs may stop to ask a person. What asks counts for all of them, unless the code shows that
        it's only for another graph of the file."""
        asks = {n for n, part in enumerate(self._parts) if part.asks}
        if not asks:
            return set()
        graphs = {*names, *variables, *(function.name for function in self.factories)}
        of = {name: self._parts_of(name) for name in graphs}
        nobodys = asks - set().union(*of.values())
        return {name for name in names if nobodys or not of[name] or of[name] & asks}

    def _parts_of(self, name: str) -> set[int]:
        """The parts of the file that something in it is made from, by their place in `_parts`."""
        seen, left, parts = {name}, [name], set()
        while left:
            now = left.pop()
            new = {n for n in self._by_name.get(now, ()) if n not in parts}
            parts |= new
            names = set().union(*(self._parts[n].uses for n in new)) - seen
            seen |= names
            left += names
        return parts

    @cached_property
    def _by_name(self) -> dict[str, list[int]]:
        """The parts that say what each name is, or change it."""
        by_name: dict[str, list[int]] = {}
        for n, part in enumerate(self._parts):
            for name in part.names | part.acts_on:
                by_name.setdefault(name, []).append(n)
            # `Bot` is all that was laid open of it.
            for name in {name.partition(".")[0] for name in part.names if "." in name}:
                by_name.setdefault(name, []).append(n)
        return by_name

    @cached_property
    def _parts(self) -> list[_Part]:
        # A class that is laid open is here as its parts.
        nodes = [n for n in self.body if not (isinstance(n, ast.ClassDef) and n.name in (self.starts or ()))]
        handed = [_handed([node]) for node in nodes]
        everywhere = set().union(*handed)
        parts = [
            _Part({name}, set(), set(), self._import_asks(imported, name in everywhere))
            for name, imported in self.imported.items()
        ]
        for node, here in zip(nodes, handed, strict=True):
            uses = _uses(node)
            names = {name for n in _own([node]) for name, _ in _bindings(n)}
            gives = isinstance(node, (*_SCOPES, ast.Assign, ast.AnnAssign, ast.Import, ast.ImportFrom)) and names
            acts_on = _added_to(node) & uses if gives else uses
            # As in `builder.add_node("ask", steps.ask)`.
            elsewhere = [
                f"{self.imported[module]}.{name}"
                for module, _, name in (written.partition(".") for written in here)
                if name and module in self.imported
            ]
            asks = _asks([node], self.imported, everywhere) or any(self._import_asks(e, True) for e in elsewhere)
            parts.append(_Part(names, uses, acts_on, asks))
        return parts

    def _import_asks(self, imported: str, handed: bool) -> bool:
        """Whether something from another file may stop to ask a person. `handed` is whether it's a step or a tool."""
        if not (there := self.look(imported)):
            return False
        file, name = there
        if (name, handed) not in file.asks:
            asks = False
            if leads_to := _follow(name, lambda _: there):
                reader, called = leads_to
                # All of the file for a variable, such as a list of tools.
                node = reader.scope(called)
                nodes = [node] if node else reader.body
                asks = _asks(nodes, reader.imported, _handed(nodes) | ({called} if handed else set()))
            file.asks[name, handed] = asks
        return file.asks[name, handed]

    def scope(self, name: str) -> _Function | ast.ClassDef | None:
        """The function or class that a name of the file stands for."""
        last = (self.bound.get(name) or [None])[-1]
        return last if isinstance(last, (*_FUNCTIONS, ast.ClassDef)) else None

    def cant_answer(self, name: str) -> str:
        variables, _ = self._held()
        function = self._function(name)
        made = self.factories.get(function) if function else variables.get(name)
        if made is None and not function:
            # What it's made from can be another file's, such as a class that builds the graph.
            graphs = [graph for imported in self._behind(name) for graph in _graphs_in(imported, self.look)]
            if graphs and all(graph.cant_run for graph in graphs):
                return graphs[0].cant_run
        if made and made.cant_run:
            return made.cant_run
        return ASKS_A_PERSON if self._asking([name], variables) else ""

    def _behind(self, name: str) -> list[str]:
        """What the file imports that the value of a variable is made from, through its other variables."""
        seen, left, found = {name}, [name], []
        while left:
            if (now := left.pop()) in self.imported:
                found.append(self.imported[now])
            bindings = [pair for node in self.bound.get(now, ()) for pair in _bindings(node)]
            for value in (given for bound, given in bindings if given and bound == now):
                names = {n.id for n in ast.walk(value) if isinstance(n, ast.Name)}
                left += names - seen
                seen |= names
        return found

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
        classes = outer.classes | _classes(nodes)
        names = _Names(held, _imports(nodes, outer.imported), classes, self.look, later=True)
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
        names = _Names(outer, _imports(nodes, outer.imported), outer.classes | _classes(nodes), self.look)
        return self._first_new_graph(nodes, self._variables(nodes, names))

    def _first_new_graph(self, nodes: Iterable[ast.AST], names: _Names) -> tuple[int, str] | None:
        for node in nodes:
            if isinstance(node, ast.Call) and self._is_new_graph(node, names):
                made = self._made(node, names)
                return node.lineno, made.cant_run if made else ""
        return None


def _given_names(nodes: Iterable[ast.AST]) -> set[str]:
    """The names that code gives a value to and that are its own, as a class's body or a function has them."""
    nodes = list(_own(nodes))
    outer = {name for n in nodes if isinstance(n, ast.Global) for name in n.names}
    # `import a.b` gives `a`, which can't be called anything else without it meaning `a.b`.
    outer |= {
        a.name.partition(".")[0]
        for n in nodes
        if isinstance(n, ast.Import)
        for a in n.names
        if "." in a.name and not a.asname
    }
    # What it keeps in `self` has a dot by now.
    return {name for n in nodes for name, _ in _bindings(n) if "." not in name} - outer


class _Private(ast.NodeTransformer):
    """Gives the private names in a class, such as `self.__graph`, the ones that Python does: `_Bot__graph`."""

    def __init__(self, of: str) -> None:
        self.of = of.lstrip("_")

    def _name(self, name: str) -> str:
        return f"_{self.of}{name}" if self.of and name.startswith("__") and not name.endswith("__") else name

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = self._name(node.id)
        return node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        node.attr = self._name(node.attr)
        return self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = self._name(node.arg)
        return self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        # What is in it is private to that one.
        node.name = self._name(node.name)
        return node

    def visit_FunctionDef(self, node: _Function) -> ast.AST:
        node.name = self._name(node.name)
        return self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef


class _Prefixed(ast.NodeTransformer):
    """Puts a prefix, with a dot that no name of a file can have, before some names. And makes `self.graph` such a name,
    when `me` is what a method calls its first argument."""

    def __init__(self, prefix: str, names: Collection[str] = (), me: str = "") -> None:
        self.prefix = prefix
        self.names = names
        self.me = me

    def _name(self, name: str) -> str:
        return self.prefix + name if name in self.names else name

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = self._name(node.id)
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = self._name(node.arg)
        return self.generic_visit(node)

    def visit_alias(self, node: ast.alias) -> ast.AST:
        if (called := node.asname or node.name) in self.names:
            node.asname = self.prefix + called
        return node

    def visit_FunctionDef(self, node: _Function) -> ast.AST:
        node.name = self._name(node.name)
        return self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        node.name = self._name(node.name)
        return self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        if self.me and isinstance(node.value, ast.Name) and node.value.id == self.me:
            return ast.copy_location(ast.Name(self.prefix + node.attr, node.ctx), node)
        return node


def _follow(name: str, look: Look) -> tuple[_Reader, str] | None:
    """The file that an import leads to in the end, through those that only pass it on, and what it's called there."""
    for _ in range(10):
        if not (there := look(name)) or (reader := there[0].reader) is None:
            return None
        file, called = there
        if called not in reader.imported or called in reader.classes:
            return reader, called
        name, look = reader.imported[called], file.look
    return None


def _graphs_in(name: str, look: Look) -> list[Made]:
    """The graphs that an imported function or class builds, wherever in it."""
    if not (there := _follow(name, look)):
        return []
    reader, called = there
    node = reader.scope(called)
    inside = list(ast.walk(node)) if node else []
    names = _Names({}, _imports(inside, reader.imported), reader.classes, reader.look)
    calls = (n for n in inside if isinstance(n, ast.Call) and reader._maker(n.func, names))
    return [made for call in calls if (made := reader._made(call, names))]


def _handed(nodes: Iterable[ast.AST]) -> set[str]:
    """What the code may give a graph as a step or a tool, as it's written there: `ask`, or `steps.ask`."""
    handed: set[str] = set()
    for node in chain.from_iterable(map(ast.walk, nodes)):
        given: list[ast.expr] = []
        if isinstance(node, _FUNCTIONS) and any("tool" in ast.dump(d) for d in node.decorator_list):
            handed.add(node.name)
        elif isinstance(node, ast.List):
            given = node.elts
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("add_node", "add_sequence"):
            given = node.args
        handed |= {e.id if isinstance(e, ast.Name) else ast.unparse(e) for e in given if isinstance(e, _NAMED)}
    return handed


def _asks(nodes: Iterable[ast.AST], imported: dict[str, str], handed: set[str]) -> bool:
    """Whether code that a graph runs may stop to ask a person: LangGraph's own ways to, or `input()` in a step or tool
    of the graph, which `handed` names."""
    everything = [n for node in nodes for n in ast.walk(node)]
    imported = _imports(everything, imported)
    for node in everything:
        if isinstance(node, _FUNCTIONS) and node.name in handed:
            if any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "input" for n in ast.walk(node)):
                return True
        if not isinstance(node, ast.Call):
            continue
        if imported.get(getattr(node.func, "id", ""), "") in STOPS_FOR_A_PERSON:
            return True
        if any(k.arg == "interrupt_on" and isinstance(k.value, ast.Dict) and k.value.keys for k in node.keywords):
            return True
    return False


def _uses(node: ast.AST) -> set[str]:
    """The names in a piece of code, without those that are a function's own."""
    if isinstance(node, ast.Name):
        return {node.id}
    inside = node.body if isinstance(node, _FUNCTIONS) else [node.body] if isinstance(node, ast.Lambda) else []
    ids = {id(child) for child in inside}
    outside = [child for child in ast.iter_child_nodes(node) if id(child) not in ids]
    used = set().union(*map(_uses, inside))
    if isinstance(node, (*_FUNCTIONS, ast.Lambda)):
        used -= {a.arg for a in ast.iter_child_nodes(node.args) if isinstance(a, ast.arg)} | _given_names(inside)
    return used.union(*map(_uses, outside))


def _added_to(node: ast.AST) -> set[str]:
    """What the code adds something to, as in `builder.add_node(...).add_edge(...)`."""
    found = set()
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and getattr(call.func, "attr", "").startswith("add_"):
            found.add(getattr(_start_of(call), "id", ""))
    return found


def _start_of(value: ast.expr | None) -> ast.expr | None:
    """What a chain of calls starts with: `make()` in `await make().compile()`, and `builder` in `builder.compile()`."""
    while True:
        if isinstance(value, ast.Await):
            value = value.value
        elif isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute):
            value = value.func.value
        else:
            return value


def _called(statements: Iterable[ast.stmt]) -> set[str]:
    """The functions that these statements get a value from by calling them outright."""
    values = (_start_of(getattr(node, "value", None)) for node in statements)
    return {value.func.id for value in values if isinstance(value, ast.Call) and isinstance(value.func, ast.Name)}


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
    """Each imported name and where it comes from, until the code gives the name to a function or class of its own. A
    relative import keeps its dots: `from ..state import State` is `..state.State`."""
    imported = dict(outer or {})
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.partition(".")[0]
                imported[alias.asname or top] = alias.name if alias.asname else top
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                module = "." * node.level + (f"{node.module}." if node.module else "")
                imported[alias.asname or alias.name] = module + alias.name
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

    known: _Known = {}

    def lacks(schema: ast.expr | None) -> bool:
        fields = _fields(schema, names, known) if schema else None
        return fields is not None and "messages" not in fields

    state = given("state_schema") or (call.args[0] if call.args else None)
    takes, returns = given("input", "input_schema"), given("output", "output_schema")
    # The question can go into any of them. The answer comes back from the last, or from the state.
    return all(lacks(schema) for schema in (state, takes, returns) if schema) and bool(state) or lacks(returns or state)


_Known = dict[tuple[Look, str], set[str] | None]
"""The fields of the classes that were looked at, by the class's name and what looks for its file's imports. That one
stays the same for a file when what was read of it is let go of."""


def _fields(schema: ast.expr, names: _Names, known: _Known) -> set[str] | None:
    """The fields of a class, or None when some of them come from outside the repository."""
    if isinstance(schema, ast.Name):
        name = schema.id
        if name in names.classes:
            return _fields_of(name, names, known)
        there = _follow(names.imported[name], names.look) if name in names.imported else None
    elif isinstance(schema, ast.Attribute) and getattr(schema.value, "id", None) in names.imported:
        # As in `import state` and then `state.State`.
        there = _follow(f"{names.imported[getattr(schema.value, 'id', '')]}.{schema.attr}", names.look)
    else:
        return None
    return _fields_of(there[1], there[0].names, known) if there else None


def _fields_of(name: str, names: _Names, known: _Known) -> set[str] | None:
    key = (names.look, name)
    if key in known or name not in names.classes:
        return known.get(key)
    # Until it's worked out, which also stops at a class that is made from itself.
    known[key] = None
    node = names.classes[name]
    if isinstance(node, ast.Call):
        known[key] = _fields_in_call(node, names)
        return known[key]
    assert isinstance(node, ast.ClassDef)
    fields = {n.target.id for n in node.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
    for base in node.bases:
        called = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", "")
        origin = names.imported.get(called, called)
        if origin.rpartition(".")[2] in STATE_BASES and not origin.startswith("."):
            continue
        inherited = _fields(base, names, known)
        if inherited is None:
            return None
        fields |= inherited
    known[key] = fields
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
