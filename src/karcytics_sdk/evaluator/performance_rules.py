"""Performance checks (KS38x): patterns that break or slow down at scale.

Each one is visible in the source alone and has bitten a real plugin:

* KS380 a numba kernel compiled with ``parallel=True``. Numba's default
  threading layer (workqueue) aborts the whole process when two threads run
  parallel kernels at once, and plugins call analysis code from several
  threads (the task scheduler, off-thread renders, propagation).
* KS381 / KS382 a numba kernel without ``cache=True`` (recompiled on every
  launch) or ``nogil=True`` (blocks every other thread, the GUI included,
  while it runs).
* KS383 noise from a fixed seed drawn by position in an input array: the
  same element gets different noise depending on which slice or subset it
  arrives in, so two code paths over the same data disagree.
* KS384 a NumPy array encoded as base64 text (33% larger, an encode and a
  decode copy each way) where the transport carries bytes natively.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from .model import Finding
from .registry import make_finding
from .source import SourceFile, collect_imports

_Function = ast.FunctionDef | ast.AsyncFunctionDef

_NUMBA_COMPILERS = {"numba.njit", "numba.jit"}
_SEEDED_GENERATORS = {"numpy.random.default_rng", "numpy.random.RandomState", "numpy.random.Generator"}
# Draws that produce one value per element (sampling such as `choice` picks
# elements rather than adding noise to them, and is not flagged).
_NOISE_METHODS = {
    "uniform",
    "normal",
    "standard_normal",
    "random",
    "random_sample",
    "rand",
    "randn",
    "integers",
    "randint",
    "lognormal",
    "exponential",
    "laplace",
    "logistic",
    "poisson",
    "gamma",
    "beta",
}
_BASE64_ENCODERS = {
    "base64.b64encode",
    "base64.standard_b64encode",
    "base64.urlsafe_b64encode",
    "base64.encodebytes",
}
_ARRAY_SERIALISERS = {"numpy.save", "numpy.savez", "numpy.savez_compressed"}
_ARRAY_TO_BYTES = {"tobytes", "tostring"}


class _Resolver:
    """Dotted origin of names, through the file's imports."""

    def __init__(self, tree: ast.AST) -> None:
        self._names = collect_imports(tree)

    def dotted(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return self._names.get(node.id)
        if isinstance(node, ast.Attribute):
            base = self.dotted(node.value)
            return f"{base}.{node.attr}" if base else None
        return None


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


# ── Numba kernels (KS380-KS382) ──────────────────────────────────────


def _numba_findings(source: SourceFile, resolver: _Resolver) -> Iterator[Finding]:
    for node in ast.walk(source.tree):
        if not isinstance(node, _Function):
            continue
        for decorator in node.decorator_list:
            call = decorator if isinstance(decorator, ast.Call) else None
            if resolver.dotted(call.func if call else decorator) not in _NUMBA_COMPILERS:
                continue
            options = {k: _keyword(call, k) for k in ("parallel", "cache", "nogil")} if call else {}
            line = decorator.lineno
            if _is_true(options.get("parallel")):
                yield make_finding("KS380", source.rel, f"`{node.name}` is compiled with parallel=True", line=line)
            if not _is_true(options.get("cache")):
                yield make_finding("KS381", source.rel, f"`{node.name}` has no cache=True", line=line)
            if not _is_true(options.get("nogil")):
                yield make_finding("KS382", source.rel, f"`{node.name}` has no nogil=True", line=line)


# ── Fixed-seed noise by position (KS383) ─────────────────────────────


def _module_constants(tree: ast.Module) -> set[str]:
    """Module-level names bound to a number literal (`SEED = 0`)."""
    found: set[str] = set()
    value: ast.expr | None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            value, targets = node.value, node.targets
        elif isinstance(node, ast.AnnAssign):
            value, targets = node.value, [node.target]
        else:
            continue
        if value is None:  # a bare annotation, `SEED: int`
            continue
        if isinstance(value, ast.Constant) and isinstance(value.value, int | float):
            found.update(t.id for t in targets if isinstance(t, ast.Name))
    return found


def _is_fixed_seed(node: ast.expr, constants: set[str]) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return True
    return isinstance(node, ast.Name) and node.id in constants


def _seeded_call(node: ast.expr, resolver: _Resolver, constants: set[str]) -> bool:
    """`np.random.default_rng(0)` (or RandomState/Generator) with a literal or constant seed."""
    if not isinstance(node, ast.Call) or resolver.dotted(node.func) not in _SEEDED_GENERATORS:
        return False
    seed = node.args[0] if node.args else _keyword(node, "seed")
    return seed is not None and _is_fixed_seed(seed, constants)


def _names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _derived_from_parameters(function: _Function) -> set[str]:
    """The function's parameters, plus local names assigned from expressions using them."""
    args = function.args
    derived = {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs] if a.arg not in ("self", "cls")}
    assigns = [n for n in ast.walk(function) if isinstance(n, ast.Assign)]
    changed = True
    while changed:
        changed = False
        for node in assigns:
            if _names_in(node.value) & derived:
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id not in derived:
                        derived.add(target.id)
                        changed = True
    return derived


def _sized_by(node: ast.expr, derived: set[str]) -> str | None:
    """The input a size expression follows: `x.shape`, `x.shape[0]`, `x.size` or `len(x)`."""
    if isinstance(node, ast.Subscript):
        node = node.value
    if isinstance(node, ast.Attribute) and node.attr in ("shape", "size") and isinstance(node.value, ast.Name):
        return node.value.id if node.value.id in derived else None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Name)
    ):
        return node.args[0].id if node.args[0].id in derived else None
    return None


def _noise_findings(source: SourceFile, resolver: _Resolver) -> Iterator[Finding]:
    if not isinstance(source.tree, ast.Module):
        return
    constants = _module_constants(source.tree)
    reported: set[int] = set()  # a nested function is walked inside its parent too
    for function in (n for n in ast.walk(source.tree) if isinstance(n, _Function)):
        generators = {
            target.id
            for node in ast.walk(function)
            if isinstance(node, ast.Assign) and _seeded_call(node.value, resolver, constants)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        derived = _derived_from_parameters(function)
        for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
            func = call.func
            if not (isinstance(func, ast.Attribute) and func.attr in _NOISE_METHODS):
                continue
            owner = func.value
            seeded = (isinstance(owner, ast.Name) and owner.id in generators) or _seeded_call(
                owner, resolver, constants
            )
            if not seeded or id(call) in reported:
                continue
            for size in [*call.args, *(k.value for k in call.keywords if k.arg == "size")]:
                follows = _sized_by(size, derived)
                if follows:
                    reported.add(id(call))
                    yield make_finding(
                        "KS383",
                        source.rel,
                        f"noise from a fixed seed is drawn per position of `{follows}`",
                        line=call.lineno,
                    )
                    break


# ── Arrays as base64 text (KS384) ────────────────────────────────────


def _base64_findings(source: SourceFile, resolver: _Resolver) -> Iterator[Finding]:
    reported: set[int] = set()
    for function in (n for n in ast.walk(source.tree) if isinstance(n, _Function)):
        calls = [n for n in ast.walk(function) if isinstance(n, ast.Call)]
        serialises_array = any(
            resolver.dotted(c.func) in _ARRAY_SERIALISERS
            or (isinstance(c.func, ast.Attribute) and c.func.attr in _ARRAY_TO_BYTES)
            for c in calls
        )
        if not serialises_array:
            continue
        for call in calls:
            if resolver.dotted(call.func) in _BASE64_ENCODERS and id(call) not in reported:
                reported.add(id(call))
                yield make_finding(
                    "KS384", source.rel, f"`{function.name}` encodes array bytes as base64", line=call.lineno
                )


def run_performance_rules(source: SourceFile) -> Iterator[Finding]:
    """Yield every performance finding for one non-test source file."""
    if source.zone == "tests":
        return
    resolver = _Resolver(source.tree)
    yield from _numba_findings(source, resolver)
    yield from _noise_findings(source, resolver)
    yield from _base64_findings(source, resolver)
