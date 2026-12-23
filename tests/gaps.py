"""Break the terminal on purpose, one small way at a time, and list the breaks that no test notices.

Run `python3 -m tests.gaps` to try everything, or name the files you changed: `python3 -m tests.gaps agent_terminal/book.py`.
Each break is tried in a throwaway copy, with an empty home folder and no way out to the internet.
Breaks we chose to live with are in `gaps_left.toml`, with the reason.
"""

import ast
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import FrameType
from typing import Any, cast

ROOT = Path(__file__).parent.parent
LEFT = ROOT / "tests/gaps_left.toml"
NEEDED = ("agent_terminal", "tests", "skills", "agent-terminal", "AGENTS.md", "README.md", "pyproject.toml")
STUCK_AFTER_TIMES_AS_LONG = 5
AT_ONCE = max((os.cpu_count() or 2) - 2, 1)
NOBODY_LISTENS_HERE = "http://127.0.0.1:9"
FEWER_RANDOM_WATCHES = "15"

SIGNS: dict[type, tuple[type, ...]] = {
    ast.Lt: (ast.LtE, ast.GtE), ast.LtE: (ast.Lt, ast.Gt), ast.Gt: (ast.GtE, ast.LtE), ast.GtE: (ast.Gt, ast.Lt),
    ast.Eq: (ast.NotEq,), ast.NotEq: (ast.Eq,), ast.In: (ast.NotIn,), ast.NotIn: (ast.In,), ast.Is: (ast.IsNot,),
    ast.IsNot: (ast.Is,), ast.Add: (ast.Sub,), ast.Sub: (ast.Add,), ast.Mult: (ast.Div,), ast.Div: (ast.Mult,),
    ast.FloorDiv: (ast.Mult,), ast.Mod: (ast.Mult,), ast.Pow: (ast.Mult,), ast.BitOr: (ast.BitAnd,),
    ast.BitAnd: (ast.BitOr,), ast.USub: (ast.UAdd,)}
CALLS = {"min": "max", "max": "min", "any": "all", "all": "any", "sorted": "list", "reversed": "iter", "abs": "float",
         "upper": "lower", "lower": "upper", "startswith": "endswith", "endswith": "startswith", "fullmatch": "match"}

Function = tuple[str, int]


class Outcome(StrEnum):
    """What the tests said about a break. One that never finishes would be noticed, but a slow computer looks the same."""

    MISSED = "missed"
    NOTICED = "noticed"
    STUCK = "stuck"


@dataclass(frozen=True)
class Break:
    file: str
    line: int
    name: str
    code: str
    outermost_function: ast.stmt | None


def enum_members() -> dict[str, list[str]]:
    tree = ast.parse((ROOT / "agent_terminal/model.py").read_text())
    return {node.name: [ast.unparse(part.targets[0]) for part in node.body if isinstance(part, ast.Assign)]
            for node in tree.body if isinstance(node, ast.ClassDef) and "StrEnum" in map(ast.unparse, node.bases)}


ENUMS = enum_members()
SQL_CONDITION = re.compile(r"[\w?]+ is null|\w+[=<][\w?]+")


def is_sentence(text: str) -> bool:
    return text.count(" ") > 1


def edits(node: ast.AST) -> Iterator[tuple[str, Any, str]]:
    """Ways to get this piece wrong: the field to change, what to, and a name for it if before and after won't do."""
    match node:
        case ast.Compare(ops=ops):
            for place, sign in enumerate(ops):
                yield from (("ops", [*ops[:place], other(), *ops[place + 1:]], "") for other in SIGNS[type(sign)])
        case ast.BoolOp(values=values):
            for place, value in enumerate(values):
                yield "values", values[:place] + values[place + 1:], f"without `{ast.unparse(value)}`"
        case ast.BinOp(op=op) | ast.AugAssign(op=op) | ast.UnaryOp(op=op) if type(op) in SIGNS:
            yield "op", SIGNS[type(op)][0](), ""
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            yield "operand", ast.UnaryOp(ast.Not(), operand), ""
        case ast.If(test=test) | ast.IfExp(test=test):
            yield from (("test", ast.Constant(answer), f"`if {ast.unparse(test)}` is always {answer}")
                        for answer in (True, False))
        case ast.comprehension(ifs=ifs):
            for place, test in enumerate(ifs):
                yield "ifs", ifs[:place] + ifs[place + 1:], f"without `if {ast.unparse(test)}`"
        case ast.Constant(value=bool(value)):
            yield "value", not value, ""
        case ast.Constant(value=int(value)):
            yield "value", value + 1 if value < 10 else value * 2, ""
        case ast.Constant(value=float(value)):
            yield "value", value * 2 or 1.0, ""
        case ast.Constant(value=str(value)) if " where " in value:
            for found in SQL_CONDITION.finditer(value, value.index(" where ")):
                before, condition, after = value[:found.start()], found[0], value[found.end():]
                yield "value", f"{before}({condition}) is not null{after}", f"`{condition}` in SQL is always true"
                yield "value", f"{before}not ({condition}){after}", f"`{condition}` in SQL is reversed"
        case ast.Constant(value=str(value)) if not is_sentence(value):
            yield "value", value + "~", ""
        case ast.Dict(keys=keys, values=values):
            for place, key in enumerate(keys):
                if key is not None:
                    yield "pairs", (keys[:place] + keys[place + 1:], values[:place] + values[place + 1:]), \
                        f"answer without {ast.unparse(key)}"
        case ast.Call(func=func, args=args, keywords=keywords):
            for place, keyword in enumerate(keywords):
                if keyword.arg not in (None, "strict"):
                    yield "keywords", keywords[:place] + keywords[place + 1:], f"without `{ast.unparse(keyword)}`"
            if len(args) > 1:
                yield "args", args[:-1], f"without `{ast.unparse(args[-1])}`"
            if isinstance(func, ast.Name) and func.id in CALLS:
                yield "func", ast.Name(CALLS[func.id]), ""
            if isinstance(func, ast.Attribute) and func.attr in CALLS:
                yield "func", ast.Attribute(func.value, CALLS[func.attr]), ""
        case ast.Attribute(value=ast.Name(id=name), attr=attr) if attr in ENUMS.get(name, ()):
            yield "attr", ENUMS[name][(ENUMS[name].index(attr) + 1) % len(ENUMS[name])], ""
        case ast.Return(value=ast.AST() as value) if ast.unparse(value) != "None":
            yield "value", ast.Constant(None), ""
        case ast.Slice(lower=lower, upper=upper):
            yield from ((side, None, f"`[{ast.unparse(node)}]` without its {side} end")
                        for side, end in (("lower", lower), ("upper", upper)) if end)
    for field in ("body", "orelse", "finalbody"):
        inside = getattr(node, field, None)
        steps: list[ast.stmt] = inside if isinstance(inside, list) else []
        for place, step in enumerate(steps):
            alone = isinstance(node, ast.If) and not node.orelse and len(steps) == 1
            if _can_go(step) and not alone:
                yield field, [*steps[:place], ast.Pass(), *steps[place + 1:]], f"without `{ast.unparse(step)}`"


def _can_go(step: ast.stmt) -> bool:
    match step:
        case ast.Expr(value=ast.Constant()):
            return False
        case ast.Assign(targets=[ast.Subscript() | ast.Attribute()]):
            return True
    return isinstance(step, ast.Expr | ast.AugAssign | ast.Raise | ast.Continue | ast.Break)


def harmless(node: ast.AST) -> list[ast.AST]:
    """Parts not worth changing: words in a sentence, how many decimals to show and how much to do at once.

    Names in an answer are here too, because `edits` drops each of those instead.
    """
    match node:
        case ast.JoinedStr(values=values):
            return [part for part in values if isinstance(part, ast.Constant)
                    and (" " in str(part.value) or (part is values[-1] and part.value == "."))]
        case ast.Call(func=ast.Name(id="round"), args=[_, decimals]):
            return [decimals]
        case ast.Call(func=ast.Name(id="ThreadPoolExecutor"), args=[size]):
            return [size]
        case ast.keyword(arg="strict", value=value):
            return [value]
        case ast.Dict(keys=keys):
            return [key for key in keys if key]
    return []


def pieces(node: ast.AST, where: str = "", function: ast.stmt | None = None) \
        -> Iterator[tuple[ast.AST, str, ast.stmt | None]]:
    """Every piece of code that can change an answer, so not types, decorators, descriptions or number formats."""
    if isinstance(node, ast.FunctionDef | ast.ClassDef):
        where = f"{where}.{node.name}".strip(".")
    if isinstance(node, ast.FunctionDef):
        function = function or node
    if isinstance(node, ast.If) and ast.unparse(node.test) in ("TYPE_CHECKING", "__name__ == '__main__'"):
        return
    yield node, where, function
    skipped = harmless(node)
    for field, value in ast.iter_fields(node):
        if field in ("annotation", "returns", "decorator_list", "format_spec"):
            continue
        for child in value if isinstance(value, list) else [value]:
            is_description = isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant)
            if isinstance(child, ast.AST) and not is_description and child not in skipped:
                yield from pieces(child, where, function)


def breaks(file: str) -> Iterator[Break]:
    """Leaves out any that Python turns into the same program as before, or into the same program as another."""
    tree = ast.parse((ROOT / file).read_text())
    seen, names = {_program(ast.unparse(tree))}, Counter[str]()
    for node, where, function in list(pieces(tree)):
        before = ast.unparse(node).split("\n")[0]
        for field, value, name in list(edits(node)):
            changes = dict(zip(("keys", "values"), value, strict=True)) if field == "pairs" else {field: value}
            old = {changed: getattr(node, changed) for changed in changes}
            for changed, new in changes.items():
                setattr(node, changed, new)
            code = ast.unparse(tree)
            after = ast.unparse(node).split("\n")[0]
            name = f"{file} {where or 'top'}: {name or f'`{before}` became `{after}`'}"
            for changed, was in old.items():
                setattr(node, changed, was)
            if (program := _program(code)) and program not in seen:
                seen.add(program)
                names[name] += 1
                yield Break(file, _line(node), name + (f" #{names[name]}" if names[name] > 1 else ""), code,
                            function)


def _line(node: ast.AST) -> int:
    return next((part.lineno for part in ast.walk(node) if isinstance(part, ast.expr | ast.stmt)), 1)


def _program(code: str) -> str:
    try:
        return ast.dump(ast.parse(code))
    except SyntaxError:
        return ""


class Tracer(unittest.TestResult):
    """Notes how long each test takes, and which functions it goes into."""

    def __init__(self) -> None:
        super().__init__()
        self.took: dict[str, float] = {}
        self.entered: dict[Function, set[str]] = {}
        self.now, self.began = "", 0.0

    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self.now, self.began = test.id(), time.monotonic()

    def stopTest(self, test: unittest.TestCase) -> None:
        super().stopTest(test)
        self.took[test.id()] = time.monotonic() - self.began

    def __call__(self, frame: FrameType, event: str, _: Any) -> None:
        self.entered.setdefault((frame.f_code.co_filename, frame.f_code.co_firstlineno), set()).add(self.now)


def trace() -> Tracer:
    tracer = Tracer()
    threading.settrace(tracer)
    sys.settrace(tracer)
    try:
        unittest.defaultTestLoader.discover(str(ROOT), top_level_dir=str(ROOT)).run(tracer)
    finally:
        sys.settrace(None)
        threading.settrace(cast(Any, None))
    return tracer


def tests_for(one: Break, tracer: Tracer) -> list[str]:
    """The tests that go into the function that's broken, quickest first.

    Code that runs on loading can affect any test, so those all run, starting with the ones that use the file.
    """
    used = {line: tests for (file, line), tests in tracer.entered.items() if file == str(ROOT / one.file)}
    in_file = set().union(*used.values())
    if function := one.outermost_function:
        first = min([function.lineno, *(part.lineno for part in getattr(function, "decorator_list", []))])
        last = function.end_lineno or first
        entered = set().union(*(tests for line, tests in used.items() if first <= line <= last))
        if "" not in entered:
            return sorted(entered, key=lambda test: tracer.took[test])
    return sorted(tracer.took, key=lambda test: (test not in in_file, tracer.took[test]))


class Copies:
    """Throwaway copies of the project, so that breaks can be tried side by side."""

    longest_wait: float | None = None

    def __init__(self, folder: Path) -> None:
        self.free: queue.SimpleQueue[Path] = queue.SimpleQueue()
        for number in range(AT_ONCE):
            copy = folder / str(number)
            for name in NEEDED:
                source = ROOT / name
                if source.is_dir():
                    shutil.copytree(source, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
                else:
                    shutil.copy2(source, copy / name)
            self.free.put(copy)

    def run(self, changed: dict[str, str], tests: list[str]) -> Outcome:
        copy = self.free.get()
        home = copy / "home"
        home.mkdir()
        before = {file: (copy / file).read_text() for file in changed}
        try:
            for file, code in changed.items():
                (copy / file).write_text(code)
            proxies = dict.fromkeys(("http_proxy", "https_proxy", "all_proxy"), NOBODY_LISTENS_HERE)
            answer = subprocess.run(
                [sys.executable, "-m", "unittest", "-f", *tests], cwd=copy, timeout=self.longest_wait,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                env={"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(home), "PYTHONHASHSEED": "0",
                     "AGENT_TERMINAL_RUNS": FEWER_RANDOM_WATCHES,
                     "PYTHONDONTWRITEBYTECODE": "1", "no_proxy": "127.0.0.1,localhost", **proxies})
            return Outcome.MISSED if answer.returncode == 0 else Outcome.NOTICED
        except subprocess.TimeoutExpired:
            return Outcome.STUCK
        finally:
            for file, code in before.items():
                (copy / file).write_text(code)
            shutil.rmtree(home, ignore_errors=True)
            self.free.put(copy)


def main(files: list[str]) -> int:
    shipped = [str(path.relative_to(ROOT)) for path in sorted((ROOT / "agent_terminal").rglob("*.py"))]
    if unknown := set(files) - set(shipped):
        sys.exit(f"These aren't files in agent_terminal/: {', '.join(sorted(unknown))}")
    chosen = files or shipped
    tracer = trace()
    if not tracer.wasSuccessful():
        sys.exit("Some tests already fail. Fix those first: python3 -m unittest")
    everything = [one for file in chosen for one in breaks(file)]
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(AT_ONCE) as pool:
        copies = Copies(Path(folder))
        began = time.monotonic()
        rewritten = {file: ast.unparse(ast.parse((ROOT / file).read_text())) for file in shipped}
        if {*pool.map(lambda _: copies.run(rewritten, list(tracer.took)), range(AT_ONCE))} != {Outcome.MISSED}:
            sys.exit("The tests pass here but fail in a copy with nothing broken, so this can't tell you anything. "
                     "Copies have an empty home folder and no internet, and run side by side.")
        copies.longest_wait = (time.monotonic() - began) * STUCK_AFTER_TIMES_AS_LONG
        print(f"Trying {len(everything)} breaks, {AT_ONCE} at a time.", flush=True)

        def attempt(one: Break) -> Outcome:
            tests = tests_for(one, tracer)
            return copies.run({one.file: one.code}, tests) if tests else Outcome.MISSED

        outcomes = list(zip(everything, pool.map(attempt, everything), strict=True))
    missed, stuck = ([one for one, outcome in outcomes if outcome == kind] for kind in (Outcome.MISSED, Outcome.STUCK))
    return report(chosen, everything, missed, stuck)


def report(chosen: list[str], tried: list[Break], missed: list[Break], stuck: list[Break]) -> int:
    left = {name for group in tomllib.loads(LEFT.read_text())["left"] for name in group["breaks"]}
    new = [one for one in missed if one.name not in left]
    listed = {name for name in left if name.split(" ")[0] in chosen}
    gone = listed - {one.name for one in tried}
    noticed = listed - gone - {one.name for one in missed + stuck}
    for word, breaks_like_it in (("STUCK ", stuck), ("MISSED", new)):
        for one in breaks_like_it:
            print(f"{word}  {one.file}:{one.line}  {one.name.split(' ', 1)[1]}")
    for word, names in (("GONE   ", gone), ("NOTICED", noticed)):
        for name in sorted(names):
            print(f"{word} {name}")
    print(f"{len(tried)} breaks: {len(tried) - len(missed) - len(stuck)} noticed, {len(stuck)} stuck, "
          f"{len(missed) - len(new)} left on purpose, {len(new)} missed.")
    if stuck:
        print("The ones marked STUCK ran out of time. A test would hang, or this computer was busy, so try them again.")
    if new:
        print("For each one missed, add a test of what a user would see, or list it in gaps_left.toml with the reason.")
    if gone:
        print("The ones marked GONE are for code that has changed. Take them out of gaps_left.toml.")
    if noticed:
        print("The ones marked NOTICED are in gaps_left.toml, but a test caught them. If one does every time, take it out.")
    return int(bool(new or gone))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
