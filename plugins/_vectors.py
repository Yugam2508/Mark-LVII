"""
plugins/_vectors.py — steps with vectors and matrices, checked like any other.

    c = checker(problem)        _working.Checker, or VectorChecker when the problem has vectors or matrices; used the same way
    shape_of(info)              "3", "2x2" or "" for a symbol of plugins/_problem.py: {"value": "(3, -1, 2) N", "unit": "N", "shape": "3"}
    given(name, info)           "F = (3, -1, 2)[N]" as a tree to draw

A vector is written out in its components, F_x, F_y, F_z (x_1, x_2 beside a matrix, A_12 in one), and every vector equation becomes one
ordinary equation for each of them. Those go to plugins/_working.py, which knows about units, rounding, several solutions and slips that
are carried on. So nothing here decides whether numbers agree. What is added: which entry went wrong, the slips people make
with vectors (the order of a cross product, rows and columns swapped, the middle sign), eigenvectors, which are only fixed up to
a factor, and row operations on a matrix.

A line that has no meaning (a vector equal to a number) is wrong only when no usual shorthand gives it one: F = 5 N can mean its length.
"""
from __future__ import annotations

import itertools
import re

import numpy as np

from plugins import _working
from plugins._mathline import LineError, has_vectors, names as _names, parse
from plugins._working import (BUILT_IN, NONE, ONE, TWO, ZERO, Checker, WorkingError, _add, _Clock, _div, _fn, _literal, _map, _mul, _SAFE, _sub,
                              _TimeUp, _tidy, _Undecided, _walk)

MAX_SIDE, MAX_ENTRIES = 6, 25
OK = ("right", "rounded", "one_of")
AXES = "xyz"
ELEMENTWISE = ("diff", "int", "sum")
MINUS = ("neg", ONE)


class _Shape(_Undecided):
    """The sizes don't go together: the text says how."""


class Arr:
    """Rows and columns of ordinary trees. A vector is one column."""
    __slots__ = ("m", "n", "e")

    def __init__(self, m: int, n: int, e):
        self.m, self.n, self.e = m, n, tuple(e)

    def __getitem__(self, at):
        return self.e[at[0] * self.n + at[1]]

    @property
    def line(self) -> bool:
        return 1 in (self.m, self.n)

    def each(self, f) -> "Arr":
        return Arr(self.m, self.n, [f(x) for x in self.e])

    @property
    def T(self) -> "Arr":
        return Arr(self.n, self.m, [self[i, j] for j in range(self.n) for i in range(self.m)])

    def size(self) -> str:
        return f"{self.m}x{self.n}" if not self.line else f"{len(self.e)} components"


def _column(e) -> Arr:
    return Arr(len(e), 1, e)


def _eye(n: int) -> Arr:
    return Arr(n, n, [ONE if i == j else ZERO for i in range(n) for j in range(n)])


def _neg(a):
    return ZERO if a == ZERO else a[1] if a[0] == "neg" else ("neg", a)


def _plus(op, a, b):
    if op == "±":
        return ("±", a, b)
    return _add(a, b) if op == "+" else _sub(a, b)


def _pad(a: Arr, b: Arr) -> tuple[Arr, Arr]:
    """(3, 4) beside (0, 0, 5): a vector in the plane has no third component."""
    if a.line and b.line and {len(a.e), len(b.e)} == {2, 3}:
        a, b = (_column((*x.e, ZERO)) if len(x.e) == 2 else _column(x.e) for x in (a, b))
    if a.line and b.line and len(a.e) == len(b.e):
        return _column(a.e), _column(b.e)
    return a, b


def _dot(a: Arr, b: Arr):
    a, b = _pad(a, b)
    if len(a.e) != len(b.e):
        raise _Shape(f"a dot product needs vectors of the same length, not {len(a.e)} and {len(b.e)}")
    total = ZERO
    for x, y in zip(a.e, b.e):
        total = _add(total, _mul(x, y))
    return total


def _cross(a: Arr, b: Arr) -> Arr:
    if not (a.line and b.line and {len(a.e), len(b.e)} <= {2, 3}):
        raise _Shape("a cross product needs two vectors with three components")
    (p, q, r), (u, v, w) = ((*x.e, ZERO)[:3] for x in (a, b))
    return _column((_sub(_mul(q, w), _mul(r, v)), _sub(_mul(r, u), _mul(p, w)), _sub(_mul(p, v), _mul(q, u))))


def _norm(a: Arr):
    if len(a.e) == 1:
        return _fn("abs", a.e[0])
    total = ZERO
    for x in a.e:
        total = _add(total, _mul(x, x) if x == ONE else ZERO if x == ZERO else ("^", x, TWO))
    return total if total in (ZERO, ONE) else _fn("sqrt", total)


def _det(a: Arr):
    if a.m != a.n:
        raise _Shape("only a square matrix has a determinant")
    if a.m == 1:
        return a.e[0]
    if a.m > 4:
        raise _Undecided
    total = ZERO
    for j in range(a.n):
        if a[0, j] != ZERO:
            term = _mul(a[0, j], _det(_minor(a, 0, j)))
            total = _add(total, term) if j % 2 == 0 else _sub(total, term)
    return total


def _minor(a: Arr, i: int, j: int) -> Arr:
    return Arr(a.m - 1, a.n - 1, [a[p, q] for p in range(a.m) for q in range(a.n) if p != i and q != j])


def _adjugate(a: Arr) -> Arr:
    if a.m != a.n:
        raise _Shape("only a square matrix has an inverse")
    if a.m == 1:
        return _eye(1)
    return Arr(a.n, a.n, [x if (i + j) % 2 == 0 else _neg(x) for i in range(a.n) for j in range(a.n) for x in (_det(_minor(a, j, i)),)])


def _product(a, b):
    if not isinstance(a, Arr):
        return b.each(lambda x: _mul(a, x)) if isinstance(b, Arr) else _mul(a, b)
    if not isinstance(b, Arr):
        return a.each(lambda x: _mul(x, b))
    if a.n == 1 and b.n == 1 and a.m > 1 and b.m > 1:                       # a b of two vectors: the dot product
        return _dot(a, b)
    if a.n != b.m and a.n == 1 and a.m == b.m:                              # v M: v is meant as a row
        a = a.T
    if a.n != b.m:
        raise _Shape(f"a {a.m}x{a.n} and a {b.m}x{b.n} matrix can't be multiplied: the columns of the first must match the rows of the second")
    out = []
    for i in range(a.m):
        for j in range(b.n):
            total = ZERO
            for k in range(a.n):
                total = _add(total, _mul(a[i, k], b[k, j]))
            out.append(total)
    return out[0] if len(out) == 1 else Arr(a.m, b.n, out)


# ── the problem's symbols ─────────────────────────────────────────────────────

def _split_value(value: str) -> tuple[str, str]:
    """"(3, -1, 2) N" -> "(3, -1, 2)", "N"."""
    value = str(value or "").strip()
    m = re.fullmatch(r"((?:vec|mat)?\s*[\[(⟨].*[\])⟩])\s*([^\d\s()\[\],;][^()\[\],;]*)?", value, re.S)
    if m:
        return m[1], (m[2] or "").strip()
    m = re.fullmatch(r"(.*(?:hat|[îĵ]|\u0302))\)?\s+\[?([^\[\]]+)\]?", value, re.S)
    return (m[1], m[2].strip()) if m else (value, "")


def _size(text) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*\(?\s*(\d)\s*(?:[x×*,]\s*(\d))?\s*,?\s*\)?\s*", str(text or ""))
    if not m or not 0 < int(m[1]) <= MAX_SIDE or m[2] and not 0 < int(m[2]) <= MAX_SIDE:
        return None
    return int(m[1]), int(m[2] or 1)


def _entries(value: str, dim: int = 3) -> Arr | None:
    """The components of a written value; None when it isn't a vector or a matrix."""
    body, _unit = _split_value(value)
    if not re.search(r"[,;]|hat|[îĵ]|\u0302", body):
        return None
    try:
        tree = parse("vec" + body if re.match(r"\([^()]*,.*\)$", body) else body, {"": {"shape": "3"}})
        got = _Lower({}, dim)(tree[1][0]) if tree[0] == "rel" and len(tree[1]) == 1 else None
    except (LineError, _Undecided, RecursionError, IndexError):
        return None
    return got if isinstance(got, Arr) and len(got.e) <= MAX_ENTRIES and max(got.m, got.n) <= MAX_SIDE else None


def shape_of(info: dict) -> str:
    """"3" for a vector, "2x3" for a matrix, "" for a number. The value decides, then what `shape` says."""
    value = str(info.get("value") or "")
    got = _entries(value) if value else None
    size = (got.m, got.n) if got else _size(info.get("shape")) if not value else None
    if not size or size == (1, 1):
        return ""
    return str(max(size)) if 1 in size else f"{size[0]}x{size[1]}"


def strangers(tree, symbols: dict) -> set[str]:
    """The names in a line that the problem doesn't have. Components, unit vectors and the identity matrix are no strangers."""
    if not any(i.get("shape") for i in symbols.values()):
        return _names(_without_axes(tree)) - set(symbols) - BUILT_IN
    ours = set(symbols) | {"I"}
    for name, info in symbols.items():
        m, n = _size(info.get("shape")) or (0, 0)
        joint = "" if "_" in name else "_"
        ours |= {f"{name}{joint}{i + 1}" for i in range(max(m, n))} | {f"{name}{joint}{a}" for a in AXES} if 1 in (m, n) else \
            {f"{name}_{i + 1}{j + 1}" for i in range(m) for j in range(n)}
    return _names(_without_axes(tree)) - ours - BUILT_IN


def _without_axes(tree):
    return _map(tree, lambda n: ZERO if n[:2] == ("call", "hat") and n[2][0][0] == "sym" and n[2][0][1] in "ijkxyz" else None)


def line_of(name: str, info: dict) -> str:
    """"F = (3, -1, 2)[N]" from a symbol and its value."""
    body, unit = _split_value(info["value"])
    unit = unit or str(info.get("unit") or "")
    return f"{name} = {body}" + (f"[{unit}]" if unit else "")


def given(name: str, info: dict) -> tuple:
    tree = parse(line_of(name, info), {name: {"shape": info.get("shape") or "3"}})
    return _marked(tree, {name} if "x" not in str(info.get("shape")) else set())


def _marked(tree, vectors: set):
    """For the drawing: an arrow over every vector."""
    def f(n):
        if n[0] == "call" and n[1] in ("arrow", "hat") and n[2][0][0] == "sym":
            return n
        return ("call", "arrow", (n,)) if n[0] == "sym" and n[1] in vectors else None
    return _map(tree, f)


# ── writing a line out in components ──────────────────────────────────────────

class _Lower:
    """A tree with vectors in it -> a number tree or an Arr. `arrays`: name -> Arr. `lengths`: a vector's name stands for its length."""
    def __init__(self, arrays: dict, dim: int = 3, lengths: bool = False, declared=()):
        self.arrays, self.dim, self.lengths, self.declared = arrays, dim, lengths, set(declared)
        squares = {a.m for a in arrays.values() if a.m == a.n}
        self.square = squares.pop() if len(squares) == 1 else 0

    def __call__(self, n):
        kind = n[0]
        if kind == "num":
            return n
        if kind == "sym":
            a = self.arrays.get(n[1])
            if a is None:
                return _eye(self.square) if n[1] == "I" and self.square and "I" not in self.declared else n
            return _norm(a) if self.lengths and a.line else a
        if kind == "unit":
            a = self(n[1])
            return a.each(lambda x: x if x == ZERO else ("unit", x, n[2])) if isinstance(a, Arr) else ("unit", a, n[2])
        if kind == "neg":
            a = self(n[1])
            return a.each(_neg) if isinstance(a, Arr) else ("neg", a)
        if kind == "fact":
            return ("fact", self.number(n[1]))
        if kind in ("+", "-", "±"):
            a, b = self(n[1]), self(n[2])
            if not isinstance(a, Arr) and not isinstance(b, Arr):
                return (kind, a, b)
            if b == ZERO:
                return a
            if a == ZERO:
                return b if kind == "+" else b.each(_neg if kind == "-" else lambda x: ("±", ZERO, x))
            if not isinstance(a, Arr) or not isinstance(b, Arr):
                flat = (a if isinstance(a, Arr) else b).line
                raise _Shape("a number can't be added to a vector" if flat else
                             "a number can't be added to a matrix: it has to multiply the identity matrix first")
            a, b = _pad(a, b)
            if (a.m, a.n) != (b.m, b.n):
                raise _Shape(f"things of different sizes can't be added: {a.size()} and {b.size()}")
            return Arr(a.m, a.n, [_plus(kind, x, y) for x, y in zip(a.e, b.e)])
        if kind == "*":
            a, b = self(n[1]), self(n[2])
            return _product(a, b) if isinstance(a, Arr) or isinstance(b, Arr) else ("*", a, b)
        if kind == "/":
            a, b = self(n[1]), self(n[2])
            if isinstance(b, Arr):
                raise _Shape(f"nothing can be divided by a {'vector' if b.line else 'matrix'}")
            return a.each(lambda x: _div(x, b)) if isinstance(a, Arr) else ("/", a, b)
        if kind == "^":
            return self.power(self(n[1]), self.number(n[2]))
        if kind == "call":
            return self.call(n[1], n[2])
        raise _Undecided

    def number(self, n):
        a = self(n)
        if isinstance(a, Arr):
            raise _Shape(f"a {'vector' if a.line else 'matrix'} stands where a number should be")
        return a

    def array(self, n) -> Arr:
        a = self(n)
        if not isinstance(a, Arr):
            raise _Shape("a number stands where a vector or a matrix should be")
        return a

    def power(self, a, p):
        if not isinstance(a, Arr):
            return ("^", a, p)
        sign, k = (-1, p[1]) if p[0] == "neg" else (1, p)
        if k[0] != "num" or not k[1].isdigit() or int(k[1]) > 6:
            raise _Undecided
        k = sign * int(k[1])
        if a.line:
            if k == 2:
                return _dot(a, a)
            raise _Shape("a vector has no such power")
        if a.m != a.n:
            raise _Shape("only a square matrix has powers")
        if k < 0:
            a = self.inverse(a)
        out = _eye(a.m)
        for i in range(abs(k)):
            out = _product(out, a) if i else a
        return out

    @staticmethod
    def inverse(a: Arr) -> Arr:
        if a.m == a.n and a.m > 3:
            raise _Undecided
        d = _det(a)
        return _adjugate(a).each(lambda x: _div(x, d))

    def call(self, f, args):
        if f == "vec":
            return _column([self.number(x) for x in args]) if len(args) > 1 else self.number(args[0])
        if f == "mat":
            rows = [[self(x) for x in row[2]] for row in args]
            if len(rows) == 1 and all(isinstance(x, Arr) and x.n == 1 for x in rows[0]) and len({x.m for x in rows[0]}) == 1:
                return Arr(rows[0][0].m, len(rows[0]), [x.e[i] for i in range(rows[0][0].m) for x in rows[0]])      # its columns
            if any(isinstance(x, Arr) for row in rows for x in row):
                raise _Undecided
            if len(rows) * len(rows[0]) > MAX_ENTRIES:
                raise _Undecided
            return Arr(len(rows), len(rows[0]), [x for row in rows for x in row])
        if f == "arrow":
            return self(args[0])
        if f in ("dot", "cross"):
            a, b = self(args[0]), self(args[1])
            if not isinstance(a, Arr) or not isinstance(b, Arr):            # 2 · 3, 5 × (1, 2)
                return _product(a, b)
            if f == "cross":
                return _cross(a, b)
            return _dot(a, b) if a.line and b.line else _product(a, b)
        if f in ("norm", "abs"):
            a = self(args[0])
            return _fn("abs", a) if not isinstance(a, Arr) else _norm(a) if a.line else _det(a) if f == "abs" else self.unknown()
        if f == "det":
            return _det(self.array(args[0]))
        if f == "tr":
            a = self.array(args[0])
            if a.m != a.n:
                raise _Shape("only a square matrix has a trace")
            total = ZERO
            for i in range(a.m):
                total = _add(total, a[i, i])
            return total
        if f == "transpose":
            return self.array(args[0]).T
        if f == "inv":
            a = self(args[0])
            return self.inverse(a) if isinstance(a, Arr) else _div(ONE, a)
        if f == "eye":
            if args[0][0] != "num" or not args[0][1].isdigit() or not 0 < int(args[0][1]) <= 5:
                raise _Undecided
            return _eye(int(args[0][1]))
        if f == "hat":
            if args[0][0] == "sym" and args[0][1] not in self.arrays:
                axis = {"i": 0, "j": 1, "k": 2, "x": 0, "y": 1, "z": 2}.get(args[0][1])
                if axis is None:
                    return ("sym", args[0][1] + "_hat")
                n = max(self.dim, axis + 1)
                return _column([ONE if i == axis else ZERO for i in range(n)])
            a = self.arrays[args[0][1]] if args[0][0] == "sym" else self.array(args[0])
            d = _norm(a)
            return a.each(lambda x: _div(x, d))
        if f == "angle":
            a, b = self.array(args[0]), self.array(args[1])
            return _fn("acos", _div(_dot(a, b), _mul(_norm(a), _norm(b))))
        if f in ELEMENTWISE:
            body, rest = self(args[0]), tuple(self.number(x) for x in args[1:])
            return body.each(lambda x: _fn(f, x, *rest)) if isinstance(body, Arr) else _fn(f, body, *rest)
        return _fn(f, *(self.number(x) for x in args))

    @staticmethod
    def unknown():
        raise _Undecided

    def relation(self, rel) -> tuple[list, Arr | None]:
        """(the ordinary equations a line stands for, the shape of its sides or None for a line about numbers)"""
        sides = [self(e) for e in rel[1]]
        arrays = [s for s in sides if isinstance(s, Arr)]
        if not arrays:
            return [("rel", tuple(sides), rel[2])], None
        if not set(rel[2]) <= {"=", "≈"}:
            raise _Undecided if "!=" in rel[2] else _Shape("vectors and matrices can't be larger or smaller than each other")
        big = max(arrays, key=lambda a: len(a.e))
        out = []
        for s in sides:
            if s == ZERO:
                s = big.each(lambda _x: ZERO)
            if not isinstance(s, Arr):
                raise _Shape(f"a {'vector' if big.line else 'matrix'} can't be equal to a single number")
            a, b = _pad(s, big)
            if (a.m, a.n) != (b.m, b.n):
                raise _Shape(f"the two sides have different sizes: {s.size()} and {big.size()}")
            out.append(a)
        if len(out) == 1:
            return [("rel", (x,), ()) for x in out[0].e], out[0]
        return [("rel", tuple(s.e[i] for s in out), rel[2]) for i in range(len(big.e))], out[0]


# ── the checker ───────────────────────────────────────────────────────────────

def is_vector_problem(problem: dict) -> bool:
    symbols = problem.get("symbols") or {}
    lines = [*(problem.get("relations") or []), problem.get("goal_expr") or ""]
    return isinstance(symbols, dict) and (any(isinstance(i, dict) and shape_of(i) for i in symbols.values())
                                          or any(isinstance(x, str) and has_vectors(x) for x in lines))


def checker(problem: dict):
    return VectorChecker(problem) if isinstance(problem, dict) and is_vector_problem(problem) else Checker(problem)


class VectorChecker:
    """The same face as _working.Checker. Everything is decided there, component by component."""
    def __init__(self, problem: dict, swaps=()):
        self.problem = problem
        self.symbols = {}
        for name, info in (problem.get("symbols") or {}).items():
            info = info if isinstance(info, dict) else {}
            self.symbols[str(name)] = {**info, "shape": shape_of(info)}
        self.shaped = {n: _size(i["shape"]) for n, i in self.symbols.items() if i["shape"]}
        lines = [x for x in problem.get("relations") or [] if x]
        trees = [self._parse(x, "relation") for x in lines]
        goal = problem.get("goal_expr") or ""
        self.goal_tree = self._parse(goal, "goal")[1][0] if goal else None
        every = [*trees, *([self.goal_tree] if self.goal_tree else [])]
        self.matrices = any(1 not in s for s in self.shaped.values()) or any(k[:2] == ("call", "mat") for t in every for k in _walk(t))
        flat = [max(s) for s in self.shaped.values() if 1 in s] + [len(k[2]) for t in every for k in _walk(t) if k[:2] == ("call", "vec")]
        third = any(k == ("call", "hat", (("sym", "k"),)) or k[:2] == ("call", "cross") for t in every for k in _walk(t))
        self.dim = 3 if third or 3 in flat or not flat else 2
        self.arrays = {n: self._letters(n, s) for n, s in self.shaped.items()}
        self.lower = _Lower(self.arrays, self.dim, declared=self.symbols)
        self.kernel: dict[str, tuple] = {}                                  # an eigenvector -> its equation (left, right)
        self.window = 0
        self._cache: dict = {}
        self._variants: dict = {}
        self.swaps = tuple(swaps)
        self.trees = [self._swap(t, self.swaps) for t in trees]
        if self.swaps:
            self.trees = [t for t in self.trees if self._unknowns(t)] + [("rel", (a, b), ("=",)) for a, b in self.swaps if self._unknowns(a)]
        self._build()

    def _parse(self, text, what: str):
        if isinstance(text, tuple):
            return text
        try:
            return parse(_tidy(text), self.symbols)
        except LineError as e:
            raise WorkingError(f"a {what} can't be read: {e}") from None
        except (RecursionError, ValueError, IndexError):
            raise WorkingError(f"a {what} can't be read") from None

    def _unknowns(self, tree) -> set:
        return {n for n in _names(tree) - BUILT_IN if not str(self.symbols.get(n, {}).get("value") or "")}

    def _letters(self, name: str, size) -> Arr:
        """v_x, v_y, v_z; v_0x when the name has an index; x_1, x_2 beside a matrix; A_12."""
        m, n = size
        if 1 not in size:
            return Arr(m, n, [("sym", f"{name}_{i + 1}{j + 1}") for i in range(m) for j in range(n)])
        k = max(size)
        if k > 3 or self.matrices or "_" not in name and all(f"{name}_{i + 1}" in self.symbols and f"{name}_{i + 1}" not in self.shaped for i in range(k)):
            return _column([("sym", f"{name}{'' if '_' in name else '_'}{i + 1}") for i in range(k)])
        return _column([("sym", f"{name}{'' if '_' in name else '_'}{AXES[i]}") for i in range(k)])

    def _build(self) -> None:
        symbols, relations = {}, []
        for name, info in self.symbols.items():
            if name not in self.arrays:
                symbols.setdefault(name, info)
                continue
            values = _entries(str(info.get("value") or ""), self.dim)
            unit = str(info.get("unit") or "") or _split_value(info.get("value"))[1]
            written = _split_value(info.get("value"))[1] or unit
            here = self.arrays[name]
            for i, s in enumerate(here.e):
                value = ""
                if values is not None and i < len(values.e):
                    x = values.e[i]
                    sign, lit = ("-", x[1]) if x[0] == "neg" else ("", x)
                    if lit[0] == "num":
                        value = f"{sign}{lit[1]} {written}".strip()
                    else:
                        relations.append(("rel", (s, ("unit", x, written) if written else x), ("=",)))
                old = symbols.get(s[1]) or self.symbols.get(s[1]) or {}
                symbols[s[1]] = {"meaning": "component", "value": value or old.get("value") or "", "unit": unit or old.get("unit") or ""}
        eigen = []
        for tree in self.trees:
            got = self._eigen(tree)
            if got:
                eigen.append(got)
                continue
            parts = tree[1] if tree[0] == "and" else (tree,)
            if tree[0] == "or":
                if any(_names(p) & set(self.arrays) or has for p in tree[1] for has in [any(k[0] == "call" and k[1] in ("vec", "mat") for k in _walk(p))]):
                    raise WorkingError("a relation with vectors can't have 'or' in it")
                relations.append(tree)
                continue
            for p in parts:
                try:
                    relations += self.lower.relation(p)[0]
                except _Shape as e:
                    raise WorkingError(f"a relation doesn't fit together: {e}") from None
                except _SAFE:
                    raise WorkingError("a relation can't be written out in components") from None
        self.singular = {name: m for name, _l, _r, m in eigen}
        for name, left, right, m in eigen:                                  # M v = 0 has a solution only when det M = 0
            self.kernel[name] = (left, right)
            unknown = {n for x in m.e for n in _names(x) - BUILT_IN if not symbols.get(n, {}).get("value")}
            if unknown:
                relations.append(("rel", (_det(m), ZERO), ("=",)))
            for s in self.arrays[name].e:
                symbols.pop(s[1], None)
        self.goals = [str(g).strip() for g in ([self.problem["goal"]] if isinstance(self.problem.get("goal"), str) else self.problem.get("goal") or [])]
        goals = [s[1] for g in self.goals if g not in self.kernel for s in (self.arrays[g].e if g in self.arrays else (("sym", g),))]
        self.flat = {"symbols": symbols, "relations": relations, "goal": goals, "components": True, "proof": self.problem.get("proof")}
        self.target = None
        if self.goal_tree is not None:
            try:
                self.target = self.lower(self.goal_tree)
            except _Shape as e:
                raise WorkingError(str(e)) from None
            except _SAFE:
                raise WorkingError("the thing to work out can't be written out in components") from None
            self.flat["goal_expr"] = ("rel", (self.target.e[0] if isinstance(self.target, Arr) else self.target,), ())
        if self.goal_tree is None and not goals and self.kernel:
            self.flat["goal"] = sorted({n for _l, _r, m in [(e[1], e[2], e[3]) for e in eigen] for x in m.e for n in _names(x) - BUILT_IN
                                        if not symbols.get(n, {}).get("value")})
        self.core = Checker(self.flat)
        self.core.window = 14
        self._kernel_lines(eigen)

    # ── eigenvectors ──
    def _eigen(self, tree):
        """(v, left, right, M) for A v = lambda v and M v = 0 with v unknown: v is only fixed up to a factor."""
        if tree[0] != "rel" or tree[2] != ("=",):
            return None
        for name in self._unknowns(tree) & set(self.arrays):
            if not self.arrays[name].line:
                continue
            k = len(self.arrays[name].e)

            def put(column):
                low = _Lower({**self.arrays, name: _column(column)}, self.dim, declared=self.symbols)
                sides = [low(e) for e in tree[1]]
                return [x.e if isinstance(x, Arr) else (ZERO,) * k if x == ZERO else None for x in sides]
            try:
                at_zero = put([ZERO] * k)
                if any(x is None or any(e != ZERO for e in x) for x in at_zero):
                    continue
                columns = [put([ONE if i == j else ZERO for i in range(k)]) for j in range(k)]
            except _SAFE:
                continue
            if any(x is None or len(x) != k for c in columns for x in c) or any(
                    name in self._made_of(self._unknowns(t)) for t in self.trees if t is not tree):
                continue
            return name, tree[1][0], tree[1][1], Arr(k, k, [_sub(columns[j][0][i], columns[j][1][i]) for i in range(k) for j in range(k)])
        return None

    def _made_of(self, names) -> set:
        return {n for n in self.arrays if n in names or any(s[1] in names for s in self.arrays[n].e)}

    def _kernel_lines(self, eigen) -> None:
        """So that "v_1 = -v_2" can be checked too: v = t w, where w is worked out from rows of M that are not zero."""
        self.direction = {}
        more, symbols = [], dict(self.flat["symbols"])
        for name, _left, _right, m in eigen:
            ways = [_column((_neg(m[i, 1]), m[i, 0])) for i in range(2)] if m.m == 2 else \
                [_cross(_column(m.e[3 * i:3 * i + 3]), _column(m.e[3 * j:3 * j + 3])) for i, j in ((0, 1), (0, 2), (1, 2))] if m.m == 3 else []
            for w in ways:
                size = [self._numbers(x) for x in w.e]
                if all(s is not None for s in size) and (np.max(np.abs(size), axis=0) > 1e-9).all():
                    t = ("sym", f"t_{name}".replace("_", "") + "_0")
                    symbols[t[1]] = {"meaning": "", "value": "", "unit": ""}
                    for s, x in zip(self.arrays[name].e, w.e):
                        symbols[s[1]] = {"meaning": "component", "value": "", "unit": ""}
                        more.append(("rel", (s, _mul(t, x)), ("=",)))
                    self.direction[name] = w
                    break
        if more:
            try:
                core = Checker({**self.flat, "symbols": symbols, "relations": self.flat["relations"] + more})
                core.window, self.core = 14, core
            except WorkingError:
                pass

    def _numbers(self, tree):
        """The values of an expression in all the worlds of the problem."""
        t = self.core.truths[0]
        try:
            v = _working._Eval(self.core.core, t.env, _Clock(0.3), deriv=t.deriv)(tree)[0]
            v = np.broadcast_to(v, len(t.group))
            return v if np.isfinite(v).all() else None
        except _SAFE:
            return None

    # ── the same questions as _working.Checker ──
    @property
    def solved(self) -> bool:
        if isinstance(self.target, Arr):
            return not self.core.truths[0].partial
        return (self.core.solved or not self.flat["goal"] and bool(self.kernel) and not self.core.truths[0].partial) and all(self._null(n) for n in self.kernel if n in self.goals)

    def value(self, name_or_expr, unit: str = "") -> dict | None:
        try:
            tree = parse(_tidy(name_or_expr), self.symbols)
            if tree[0] != "rel" or len(tree[1]) != 1:
                return None
            if tree[1][0][0] == "sym" and tree[1][0][1] in self.kernel:
                return self._any_multiple(tree[1][0][1])
            got = self.lower(tree[1][0])
        except (LineError, *_SAFE):
            return None
        return self._shown(got, unit)

    def _shown(self, got, unit: str = "") -> dict | None:
        if not isinstance(got, Arr):
            return self.core.value(("rel", (got,), ()), unit)
        each = [self.core.value(("rel", (x,), ()), unit) for x in got.e]
        if any(v is None or len(v["values"]) != 1 for v in each):
            return None
        labels = [v["text"].partition(" ")[2] for v in each if v["values"][0]] or [""]
        same = len(set(labels)) == 1
        text = [Checker.number(v["values"][0]) if same else v["text"] for v in each]
        rows = "; ".join(", ".join(text[i * got.n:(i + 1) * got.n]) for i in range(got.m))
        return {"text": (f"({', '.join(text)})" if got.line else f"[{rows}]") + (f" {labels[0]}" if same and labels[0] else ""),
                "values": [v["values"][0] for v in each]}

    def _null(self, name: str) -> list:
        """The eigenvector of each world of the problem; empty when it isn't one direction."""
        m = self.singular[name]
        values = [self._numbers(x) for x in m.e]
        if any(v is None for v in values) or self.core.truths[0].partial:
            return []
        out = []
        for world in np.array(values).T[:60]:
            _u, size, rows = np.linalg.svd(world.reshape(m.m, m.n))
            if size[-1] > 1e-7 * max(size[0], 1e-300) or len(size) > 1 and size[-2] < 1e-7 * size[0]:
                return []
            out.append(np.where(np.abs(rows[-1]) < 1e-9, 0.0, rows[-1]))
        return out

    def _any_multiple(self, name: str) -> dict | None:
        found = []
        for column in self._null(name):
            top = column[np.argmax(np.abs(column))]
            small = min((abs(x) for x in column if abs(x) > 1e-9 * abs(top)), default=1.0)
            column = column / small
            if np.abs(column - np.round(column)).max() > 1e-7:
                column = column * small / top
            column = column * (-1 if next((x for x in column if abs(x) > 1e-9), 1) < 0 else 1) + 0.0
            if not any(np.allclose(column, f, atol=1e-7) for f in found):
                found.append(column)
        if not 0 < len(found) <= 6:
            return None
        text = " or ".join("(" + ", ".join(Checker.number(round(float(x), 10)) for x in f) + ")" for f in found)
        return {"text": f"any multiple of {text}", "values": [float(x) for x in found[0]]}

    def check(self, line: str, earlier=()) -> dict:
        earlier = [str(e) for e in (earlier or ())][-_working.MAX_EARLIER:]
        state = self._state()
        clock = _Clock(2 * _working.CHECK_SECONDS)
        for i, old in enumerate(earlier):
            self._remember(self._one(old, tuple(earlier[:i]), state, clock), state)
        return self._public(self._one(str(line), tuple(earlier), state, clock))

    def check_all(self, lines) -> dict:
        out, state, lines = [], self._state(), [str(x) for x in lines]
        for i, line in enumerate(lines):
            got = self._one(line, tuple(lines[max(0, i - _working.MAX_EARLIER):i]), state, _Clock(2 * _working.CHECK_SECONDS))
            self._remember(got, state)
            out.append(self._public(got))
        return {"lines": out, "first_wrong": next((i for i, r in enumerate(out) if r["verdict"] in ("wrong", "unit")), None)}

    verify_steps = Checker.verify_steps

    @staticmethod
    def _public(got: dict) -> dict:
        return {k: v for k, v in got.items() if not k.startswith("_")}

    @staticmethod
    def _state() -> dict:
        return {"core": {"defs": {}, "slips": []}, "defs": {}, "swaps": [], "rows": [], "seen": set()}

    def _remember(self, got: dict, state: dict) -> None:
        for one in got.get("_parts", ()):
            Checker._remember({**one, "_defines": one.get("_defines")}, state["core"])
        if got.get("_names"):
            state["defs"].setdefault(*got["_names"])
        if got["verdict"] in ("wrong", "unit", "carried") and got.get("_line"):
            for rel in got["_line"][1] if got["_line"][0] == "and" else (got["_line"],):
                if rel[0] == "rel" and len(rel[1]) > 1 and set(rel[2]) <= {"=", "≈"} and _literal(rel[1][0]) is None:
                    state["swaps"].append((rel[1][0], rel[1][-1]))
        if got.get("_rows") is not None:
            state["rows"].append((got["_rows"], got["verdict"]))
        state["seen"] |= got.get("_seen", set())

    # ── one line ──
    def _one(self, line: str, earlier: tuple, state: dict, clock: _Clock) -> dict:
        key = (line, earlier)
        if key in self._cache:
            return self._cache[key]
        out = {"verdict": "unknown", "line": line, "tree": None, "why": "", "left": "", "right": "", "clue": "", "goal": False, "defines": ""}
        late = False
        try:
            self._judge(line, earlier, state, clock, out)
        except LineError as e:
            out["why"] = str(e)
        except _TimeUp:
            late = True
            out.update(verdict="unknown", clue="", why="that takes too long to work out")
        except _SAFE:
            out.update(verdict="unknown", clue="", why="that can't be worked out with numbers")
        if not late:
            if len(self._cache) > 300:
                self._cache.clear()
            self._cache[key] = out
        return out

    def _read(self, line: str) -> tuple:
        try:
            points = {w: {"shape": "3"} for w in re.findall(r"(?<![\w.])[A-Z]{2}(?!\w)", line) if w not in self.symbols and
                      all(x in self.arrays and self.arrays[x].line for x in w)}                                   # from P to Q
            tree = parse(_tidy(line), {**self.symbols, **points, "": {"shape": "3"}})
        except (RecursionError, ValueError, OverflowError, IndexError) as e:
            raise e if isinstance(e, LineError) else LineError("that line is too tangled to read") from None
        if sum(1 for _ in _walk(tree)) > 1500:
            raise LineError("that line is too long")
        short = {n.replace("_", ""): n for n in self.symbols}
        return _map(tree, lambda n: ("sym", short.get(n[1].replace("_", ""), n[1])) if n[0] == "sym" and n[1] not in self.symbols else None)

    def _draw(self, tree, extra=()) -> tuple:
        """What the line looks like on screen: |A| of a matrix is its determinant, vectors have arrows."""
        def f(n):
            if n[:2] == ("call", "abs"):
                try:
                    a = self.lower(n[2][0])
                    if isinstance(a, Arr):
                        return ("call", "norm" if a.line else "det", (_map(n[2][0], f),))
                except _SAFE:
                    pass
            if n[0] == "^" and n[2] == MINUS and n[1][0] == "sym" and n[1][1] in self.arrays:
                return ("call", "inv", (n[1],))
            if n[:2] == ("call", "cross") and not (self._arrayish(n[2][0]) or self._arrayish(n[2][1])):
                return ("*", _map(n[2][0], f), _map(n[2][1], f))
            if n[:2] == ("call", "dot") and not (self._arrayish(n[2][0]) and self._arrayish(n[2][1])):
                return ("*", _map(n[2][0], f), _map(n[2][1], f))
        return _marked(_map(tree, f), {n for n, a in self.arrays.items() if a.line} | set(extra))

    def _arrayish(self, node) -> bool:
        try:
            return isinstance(self.lower(node), Arr)
        except _SAFE:
            return True

    def _swap(self, tree, swaps):
        for a, b in swaps:
            tree = _map(tree, lambda n, a=a, b=b: b if n == a else None)
        return tree

    def _judge(self, line, earlier, state, clock, out) -> None:
        tree = self._read(line)
        pairs = {n for n in _names(tree) if len(n) == 2 and n.isalpha() and n.isupper() and n not in self.symbols and set(n) <= set(self.arrays)}
        out["tree"] = self._draw(tree, [n for n, t in state["defs"].items() if self._line_shape(t)] + list(pairs))
        tree = _map(tree, lambda n: ("-", ("sym", n[1][1]), ("sym", n[1][0])) if n[0] == "sym" and n[1] in pairs else None)
        for name, body in state["defs"].items():
            tree = _map(tree, lambda n, name=name, body=body: body if n in (("sym", name), ("call", "hat", (("sym", name[:-4]),))) else None)
        out["_line"] = tree
        parts = tree[1] if tree[0] != "rel" else (tree,)
        if tree[0] == "rel" and len(tree[1]) == 1 and self._bare(tree[1][0], earlier, state, clock, out):
            return
        if all(self._plain_matrix(e) is not None for e in tree[1]) if tree[0] == "rel" and len(tree[1]) > 1 and "≈" in tree[2] else False:
            for e in tree[1]:                                               # one matrix ~ another: row operations
                self._row_step(self._plain_matrix(e), state, out)
                if out["verdict"] == "wrong":
                    return
            return
        claim = self._claims(tree, earlier, state, clock, out)
        if claim:
            return
        if tree[0] == "rel" and self._introduces(tree, earlier, state, clock, out):
            return
        got = self._settle(tree, earlier, state["core"], clock, out)
        if got["verdict"] == "wrong" and not got.get("_carried"):
            self._explain(parts, got, earlier, state, clock)
        out.update(got)
        self._reaches(tree, state, out)

    def _line_shape(self, tree) -> bool:
        try:
            a = self.lower(tree)
        except _SAFE:
            return False
        return isinstance(a, Arr) and a.line

    # ── a verdict from the verdicts of the components ──
    def _settle(self, tree, earlier, core_state, clock, out=None) -> dict:
        """The line in the plain reading and, where a vector may stand for its length, in that one too."""
        first, trouble = None, None
        for lower in (self.lower, _Lower(self.arrays, self.dim, True, self.symbols)):
            try:
                if lower is not self.lower and not self._by_length(tree, trouble):
                    break
                got = self._components(tree, lower, earlier, core_state, clock)
            except _Shape as e:
                trouble = trouble or (str(e) if lower is self.lower else None)
                continue
            if got["verdict"] in OK or lower is self.lower and got["verdict"] == "carried":
                return got
            if first is None:
                first = got
            if not self._by_length(tree, trouble):
                break
        if trouble and (first is None or first["verdict"] != "unknown") and not self._strangers(tree):
            return {"verdict": "wrong", "why": trouble, "clue": trouble, "left": "", "right": "", "_shape": True}
        return first or {"verdict": "unknown", "why": trouble or "it can't be worked out"}

    def _by_length(self, tree, trouble) -> bool:
        """Can the names of vectors be meant as their lengths? Not in a line that treats them as vectors: a × b = b × a stays false."""
        if any(k[0] == "call" and k[1] in ("vec", "cross", "hat", "mat") for k in _walk(tree)):
            return bool(trouble) and not any(k[0] == "call" and k[1] in ("vec", "cross", "hat") for k in _walk(tree))

        def plain(n) -> bool:                                               # F d cos(theta)
            return n[0] == "*" and all(any(k[0] == "sym" and k[1] in self.arrays and self.arrays[k[1]].line for k in _walk(x)) for x in n[1:])
        return bool(trouble) or any(plain(k) for k in _walk(tree)) and not any(
            k[0] == "call" and (k[1] == "dot" or k[1] in ("norm", "abs") and k[2][0][0] != "sym") for k in _walk(tree))      # |F| = q v B

    def _strangers(self, tree) -> set:
        return _names(tree) - BUILT_IN - self.core.core.known - set(self.arrays) - {"I"} - Checker.bound(tree) - {
            k[2][0][1] for k in _walk(tree) if k[:2] == ("call", "hat") and k[2][0][0] == "sym"}

    def _core_one(self, tree, earlier, core_state, clock) -> dict:
        clock.tick()
        return self.core._one(tree, ("v", *earlier), core_state, clock)

    def _components(self, tree, lower, earlier, core_state, clock) -> dict:
        rels = tree[1] if tree[0] != "rel" else (tree,)
        lists = [lower.relation(p) for p in rels]
        if tree[0] == "or":
            if all(a is None for _l, a in lists):
                return self._as_core(self._core_one(("or", tuple(x for l, _a in lists for x in l)), earlier, core_state, clock))
            if len({len(l) for l, _a in lists}) > 1:
                raise _Undecided
            trees = [("or", tuple(l[i] for l, _a in lists)) for i in range(len(lists[0][0]))]
            arr = lists[0][1]
        else:
            trees = [x for l, _a in lists for x in l]
            arr = lists[0][1] if len(lists) == 1 else None
            if len(trees) > 1 and arr is None and all(a is None for _l, a in lists):
                return self._as_core(self._core_one(("and", tuple(trees)), earlier, core_state, clock))
        if len(trees) == 1:
            got = self._as_core(self._core_one(trees[0], earlier, core_state, clock))
            return {**got, "_arr": arr, "_trees": trees}
        each = []
        for t in trees:
            if t[0] == "rel" and len(set(t[1])) == 1:                       # 0 = 0
                each.append({"verdict": "right", "why": "", "left": "", "right": "", "clue": "", "goal": True, "_tree": None})
            else:
                each.append(self._core_one(t, earlier, core_state, clock))
        verdicts = [r["verdict"] for r in each]
        out = {"_parts": [r for r in each if "_reading" in r or r.get("_tree")], "_arr": arr, "_trees": trees, "_each": verdicts, "left": "", "right": "",
               "clue": "", "goal": all(r["goal"] for r in each)}
        bad = [i for i, v in enumerate(verdicts) if v in ("wrong", "unit")]
        if bad:
            r = each[bad[0]]
            place = self._place(arr, bad)
            out.update(verdict="unit" if all(verdicts[i] == "unit" for i in bad) else "wrong", left=r["left"], right=r["right"], _bad=bad,
                       why=(f"{place}: " if place else "") + r["why"], clue=r["clue"] if len(bad) == 1 or all(each[i]["clue"] == r["clue"] for i in bad) else "")
            return out
        if "carried" in verdicts:
            return {**out, "verdict": "carried", "why": each[verdicts.index("carried")]["why"]}
        if "unknown" in verdicts:
            return {**out, "verdict": "unknown", "why": each[verdicts.index("unknown")]["why"]}
        if "one_of" in verdicts:                                            # each fits a solution, but do they fit the same one?
            joint = self._core_one(("and", tuple(t for t in trees if t[0] == "rel" and len(set(t[1])) > 1)), earlier, core_state, clock) \
                if tree[0] != "or" else {"verdict": "one_of", "why": each[verdicts.index("one_of")]["why"], "left": "", "right": ""}
            if joint["verdict"] not in OK:
                return {**out, "verdict": "wrong", "why": "each entry fits one of the solutions, but not all of them the same one", "clue": "", "_bad": []}
            return {**out, "verdict": joint["verdict"], "why": joint["why"]}
        return {**out, "verdict": "rounded" if "rounded" in verdicts else "right",
                "why": "true to the figures written" if "rounded" in verdicts else "true in this problem"}

    @staticmethod
    def _as_core(got: dict) -> dict:
        return {**{k: v for k, v in got.items() if k in ("verdict", "why", "left", "right", "clue", "goal", "defines")}, "_parts": [got], "_defined": got.get("_defines")}

    def _place(self, arr: Arr | None, bad: list) -> str:
        if arr is None or len(bad) == len(arr.e) and len(bad) > 1:
            return ""
        if not arr.line:
            words = [f"row {i // arr.n + 1}, column {i % arr.n + 1}" for i in bad]
        elif self.matrices or len(arr.e) > 3:
            words = [f"entry {i + 1}" for i in bad]
        else:
            words = [f"the {AXES[i]} component" for i in bad]
        return " and ".join(words) if len(words) < 4 else ""

    # ── new names, expressions, answers ──
    def _introduces(self, tree, earlier, state, clock, out) -> bool:
        """"c = a - b": a name of their own for a vector."""
        if not set(tree[2]) <= {"=", "≈"}:
            return False

        def fresh(n):
            name = n[1] if n[0] == "sym" else n[2][0][1] + "_hat" if n[:2] == ("call", "hat") and n[2][0][0] == "sym" else ""
            ours = {**self.symbols, **self.core.core.short}
            if not name or name in BUILT_IN or name in ours or name in self.core.core.known or n[0] == "sym" and name == "I" and self.lower.square:
                return ""
            return "" if n[0] == "call" and (n[2][0][1] in "ijkxyz" or n[2][0][1] in self.arrays) else name
        new = [fresh(e) for e in tree[1]]
        rest = [e for e, n in zip(tree[1], new) if not n]
        if len(set(filter(None, new))) != 1 or not rest or self._strangers(("rel", tuple(rest), ())):
            return False
        name = next(filter(None, new))
        try:
            body = self.lower(rest[0])
        except _Shape as e:
            out.update(verdict="wrong", why=str(e), clue=str(e))
            return True
        if not isinstance(body, Arr):
            return False
        out["_names"], out["defines"] = (name, rest[0]), name
        out.update(verdict="unknown", why=f"this says what {name} stands for")
        if len(rest) > 1:
            got = self._settle(("rel", tuple(rest), ("=",) * (len(rest) - 1)), earlier, state["core"], clock)
            if got["verdict"] in ("wrong", "unit"):
                self._explain((("rel", tuple(rest), ("=",) * (len(rest) - 1)),), got, earlier, state, clock)
                out.update({**got, "defines": ""})
                return True
            if got["verdict"] in ("right", "rounded"):
                out.update(verdict=got["verdict"], why=got["why"])
        if self.goal_tree is not None:
            got = self._settle(("rel", (self.goal_tree, rest[-1]), ("=",)), earlier, state["core"], clock)
            if got["verdict"] in ("right", "rounded"):
                out.update({**got, "defines": "", "goal": self._final(rest[-1])})
        return True

    def _bare(self, node, earlier, state, clock, out) -> bool:
        """An expression by itself: a form of the answer, a part of it, or a matrix after a row operation."""
        targets = [self.goal_tree] if self.goal_tree is not None else [("sym", g) for g in self.goals if g in self.arrays and g not in self.kernel]
        for target in targets:
            try:
                got = self._components(("rel", (target, node), ("=",)), self.lower, earlier, {"defs": {}, "slips": []}, clock)
            except _TimeUp:
                raise
            except _SAFE:
                continue
            if got["verdict"] in ("right", "rounded", "one_of"):
                out.update(got, goal=self._final(node) and node != target)
                return True
        matrix = self._plain_matrix(node)
        if matrix is not None and self._row_step(matrix, state, out):
            return True
        if self.goal_tree is not None:
            for part in itertools.islice(_walk(self.goal_tree), 1, 30):
                try:
                    if part[0] in ("num",) or self._components(("rel", (part, node), ("=",)), self.lower, earlier, {"defs": {}, "slips": []}, clock)["verdict"] \
                            not in ("right", "rounded"):
                        continue
                except _TimeUp:
                    raise
                except _SAFE:
                    continue
                out.update(verdict="unknown", why="this is a part of the answer, not all of it")
                return True
            rel = ("rel", (self.goal_tree, node), ("=",))
            got = self._settle(rel, earlier, state["core"], clock)
            if got["verdict"] == "wrong":
                self._explain((rel,), got, earlier, state, clock)
            out.update(got, goal=False)
            return True
        if isinstance(self._try(node), Arr):
            out["why"] = "this is an expression, not a statement that can be true or false"
            return True
        return False

    def _try(self, node):
        try:
            return self.lower(node)
        except _SAFE:
            return None

    def _final(self, node) -> bool:
        a = self._try(node)
        return a is not None and all(self.core.final(x) for x in (a.e if isinstance(a, Arr) else (a,))) and not any(
            k[0] == "call" and k[1] in ("cross", "dot", "det", "inv", "transpose", "tr", "norm", "abs", "angle") for k in _walk(node)) and not (
            _names(node) & set(self.arrays))

    def _reaches(self, tree, state, out) -> None:
        """Is the whole answer there? One component after the other counts too."""
        if out["verdict"] not in ("right", "rounded", "one_of", "carried"):
            out["goal"] = False
            return
        seen = set()
        for rel in tree[1] if tree[0] != "rel" else (tree,):
            if len(rel[1]) > 1:
                for first, last in ((rel[1][0], rel[1][-1]), (rel[1][-1], rel[1][0])):
                    if self.goal_tree is not None and first == self.goal_tree and last != first and self._final(last):
                        out["goal"] = True
                        return
                    if not self._final(last):
                        continue
                    a = self._try(first)
                    if first[0] in ("sym", "call") and a is not None:
                        seen |= {x[1] for x in (a.e if isinstance(a, Arr) else (a,)) if x[0] == "sym"}
        out["_seen"] = seen
        have = seen | state["seen"]
        wanted = [{s[1] for s in self.arrays[g].e} if g in self.arrays else {g} for g in self.goals if g not in self.kernel]
        out["goal"] = bool(seen) and any(w <= have and w & seen for w in wanted) or self.goal_tree is not None and not isinstance(self.target, Arr) \
            and bool(out.get("goal"))

    # ── eigenvectors ──
    def _claims(self, tree, earlier, state, clock, out) -> bool:
        """"v = (1, 1)" is right when it is any multiple of the eigenvector."""
        rels = tree[1] if tree[0] != "rel" else (tree,)
        if not self.kernel or not all(len(r[1]) > 1 and set(r[2]) == {"="} and r[1][0][0] == "sym" and r[1][0][1] in self.kernel for r in rels):
            return False
        fits = []
        for r in rels:
            name, claim = r[1][0][1], r[1][-1]
            x = self._try(claim)
            if not isinstance(x, Arr) or not x.line or len(x.e) != len(self.arrays[name].e) or _names(claim) & set(self.kernel):
                return False
            if all(e == ZERO for e in x.e):
                out.update(verdict="wrong", why="the zero vector is never an eigenvector", clue="the zero vector is never an eigenvector")
                return True
            own = {n for n in _names(claim) - BUILT_IN if n not in self.core.core.known}
            if own:                                                         # t (1, 1): the factor doesn't matter
                x = _Lower(self.arrays, self.dim)(_map(claim, lambda n: ONE if n[0] == "sym" and n[1] in own else None))
            left, right = (_Lower({**self.arrays, name: x}, self.dim, declared=self.symbols)(e) for e in self.kernel[name])
            left, right = (s if isinstance(s, Arr) else _column([ZERO] * len(x.e)) for s in (left, right))
            pairs = tuple(("rel", (a, b), ("=",)) for a, b in zip(left.e, right.e) if a != b)
            got = self._core_one(("and", pairs) if len(pairs) > 1 else pairs[0], earlier, {"defs": {}, "slips": []}, clock) if pairs else {"verdict": "right"}
            fits.append(got["verdict"])
        if any(f in ("wrong", "unit") for f in fits):
            out.update(verdict="wrong", why="put into the equation it doesn't give back a multiple of itself",
                       clue="multiply the matrix by this vector: the result has to be the eigenvalue times the same vector")
            if state["swaps"] and self._carries(tree, state, clock):
                out.update(verdict="carried", why="this follows correctly from an earlier line that was wrong", clue="")
        elif all(f in OK for f in fits):
            out.update(verdict="rounded" if "rounded" in fits else "right", why="the matrix only stretches it; any multiple of it is just as good",
                       goal=any(r[1][0][1] in self.goals for r in rels) and all(self._final(r[1][-1]) for r in rels))
        else:
            out["why"] = "that can't be worked out with numbers"
        return True

    # ── row operations ──
    def _plain_matrix(self, node) -> np.ndarray | None:
        a = self._try(node)
        if not isinstance(a, Arr) or a.line or node[0] == "sym":
            return None
        try:
            values = [self.core.value(("rel", (x,), ()))["values"] for x in a.e]
        except TypeError:
            return None
        return np.array([v[0] for v in values]).reshape(a.m, a.n) if all(len(v) == 1 for v in values) else None

    def _systems(self) -> list[np.ndarray]:
        """[A | b] of every A x = b in the problem, and [A | I]."""
        out = []
        for tree in self.trees + [t for t in [self.goal_tree] if t]:
            for n in _walk(tree):
                if n[0] == "rel" and len(n[1]) == 2:
                    for left, right in (n[1], n[1][::-1]):
                        if left[0] == "*" and self._try(left[2]) is not None:
                            a, b = self._plain_matrix_of(left[1]), self._plain_matrix_of(right)
                            if a is not None and b is not None and len(a) == len(b):
                                out.append(np.hstack([a, b]))
        for name, s in self.shaped.items():
            if 1 not in s:
                a = self._plain_matrix_of(("sym", name))
                if a is not None:
                    out += [np.hstack([a, np.eye(len(a))])] if a.shape[0] == a.shape[1] else []
        return out

    def _plain_matrix_of(self, node) -> np.ndarray | None:
        a = self._try(node)
        if not isinstance(a, Arr):
            return None
        values = [self.core.value(("rel", (x,), ())) for x in a.e]
        if any(v is None or len(v["values"]) != 1 for v in values):
            return None
        return np.array([v["values"][0] for v in values]).reshape(a.m, a.n)

    @staticmethod
    def _strays(new: np.ndarray, old: np.ndarray, room: float) -> list[int]:
        """The rows of `new` that are no combination of the rows of `old`."""
        out = []
        for i, row in enumerate(new):
            x, *_ = np.linalg.lstsq(old.T, row, rcond=None)
            if np.abs(old.T @ x - row).max() > room * max(1.0, np.abs(row).max(), np.abs(x).max() * np.abs(old).max()):
                out.append(i)
        return out

    def _row_step(self, m: np.ndarray, state, out) -> bool:
        true = [s for s in self._systems() if s.shape == m.shape]
        if not true and not any(old.shape == m.shape for old, _v in state["rows"]):
            return False
        out["_rows"] = m
        room = 1e-9 if np.allclose(m, np.round(m), atol=1e-12) else 6e-3
        for old in true:
            if not self._strays(m, old, room):
                same = np.linalg.matrix_rank(m, 1e-6) == np.linalg.matrix_rank(old, 1e-6)
                out.update(verdict="right" if same else "wrong", why="it has the same solutions" if same else "a row was lost: two rows say the same now",
                           clue="" if same else "a row was lost: it became the same as another one")
                return True
        before = [(old, v) for old, v in state["rows"] if old.shape == m.shape]
        if before and before[-1][1] in ("wrong", "carried") and not self._strays(m, before[-1][0], room):
            out.update(verdict="carried", why="this follows correctly from an earlier line that was wrong")
            return True
        base = next((old for old, v in reversed(before) if v == "right"), true[0] if true else None)
        if base is None:
            return False
        rows = self._strays(m, base, room)
        place = "row " + " and row ".join(str(i + 1) for i in rows)
        out.update(verdict="wrong", why=f"{place} doesn't follow from the rows before", clue=f"{place}: do that row operation again, entry by entry")
        return True

    # ── what the slip was ──
    def _carries(self, tree, state, clock) -> bool:
        """Is the line true once the earlier wrong lines are taken as true?"""
        swaps = tuple(state["swaps"][-4:])
        now = self._swap(tree, swaps[::-1])
        if now != tree and not (now[0] == "rel" and len(set(now[1])) == 1):
            try:
                if self._components(now, self.lower, ("s", swaps), {"defs": {}, "slips": []}, clock)["verdict"] in ("right", "rounded"):
                    return True
            except _TimeUp:
                raise
            except _SAFE:
                pass
        if self.swaps:
            return False
        if swaps not in self._variants:
            if len(self._variants) > 12:
                self._variants.clear()
            try:
                self._variants[swaps] = VectorChecker(self.problem, swaps)
            except (WorkingError, *_SAFE):
                self._variants[swaps] = None
        other = self._variants[swaps]
        if other is None:
            return False
        if self.kernel and any(r[0] == "rel" and r[1][0][0] == "sym" and r[1][0][1] in other.kernel for r in (tree[1] if tree[0] != "rel" else (tree,))):
            out = {"verdict": "unknown"}
            return other._claims(tree, ("s",), other._state(), clock, out) and out["verdict"] in ("right", "rounded")
        try:
            return other._components(tree, other.lower, ("s",), {"defs": {}, "slips": []}, clock)["verdict"] in ("right", "rounded")
        except _TimeUp:
            raise
        except _SAFE:
            return False

    def _explain(self, rels, got: dict, earlier, state, clock) -> None:
        """Turns "wrong" into "carried" where it follows from an earlier slip; otherwise looks for the slip that explains it."""
        try:
            if state["swaps"] and self._carries(rels[0] if len(rels) == 1 else ("and", tuple(rels)), state, clock):
                got.update(verdict="carried", why="this follows correctly from an earlier line that was wrong", clue="", _bad=[])
                return
            if got.get("_shape") or len(rels) != 1:
                return
            clue = self._slip(rels[0], got, clock)
        except _SAFE:
            clue = ""
        place = self._place(got.get("_arr"), got.get("_bad") or [])
        clue = clue or got.get("clue") or ""
        got["clue"] = f"{place}: {clue}" if place and clue and place not in clue and "middle" not in clue else clue or (f"only {place} is wrong" if place else "")

    def _slip(self, rel, got, clock) -> str:
        def true(a, b) -> bool:
            """Do two things agree in every component?"""
            clock.tick()
            if isinstance(a, Arr) != isinstance(b, Arr):
                return False
            if not isinstance(a, Arr):
                a, b = _column((a,)), _column((b,))
            a, b = _pad(a, b)
            return (a.m, a.n) == (b.m, b.n) and all(
                x == y or self.core._one(("rel", (x, y), ("=",)), ("slip",), {"defs": {}, "slips": []}, clock)["verdict"] in ("right", "rounded")
                for x, y in zip(a.e, b.e))
        for i in range(len(rel[2])):
            a, b = self.lower(rel[1][i]), self.lower(rel[1][i + 1])
            if len(rel[2]) == 1 or not true(a, b):
                break
        left, right = rel[1][i], rel[1][i + 1]
        source = [left, right] + [e for t in self.trees if t[0] == "rel" and len(t[1]) == 2 for s, e in (t[1], t[1][::-1]) if s in (left, right)]
        source += [self.goal_tree] if self.goal_tree is not None else []
        source += [t[1][1] for t in self.trees if t[0] == "rel" and len(t[1]) == 2 and t[1][0][0] == "sym" and any(t[1][0] in _walk(s) for s in source[:2])]
        nodes = [k for s in source for k in itertools.islice(_walk(s), 60)]
        crossed = any(k[:2] == ("call", "cross") for k in nodes)
        if isinstance(a, Arr) and isinstance(b, Arr):
            if true(a, b.each(_neg)):
                return "every sign is the wrong way round" + (": the order in a cross product matters, a × b = −b × a" if crossed else "")
            if len(a.e) == 3 and a.line and got.get("_bad") == [1] and true(a.e[1], _neg(b.e[1])):
                return "the sign of the middle component" + (": in a cross product it is a_z b_x − a_x b_z" if crossed else "")
            if not a.line and a.m == a.n and true(a, b.T):
                return "rows and columns are swapped"
            for k in nodes:
                factors = k[1:] if k[0] == "*" else (k[1], k[1]) if k[0] == "^" and k[2] == TWO else ()
                p, q = (self._try(x) for x in factors) if factors else (None, None)
                if isinstance(p, Arr) and isinstance(q, Arr) and not p.line and not q.line:
                    for other, value in ((a, b), (b, a)):
                        if other_is(self, k, left if other is a else right, source) and p.n == p.m == q.n == q.m:
                            if k[0] == "*" and true(_product(q, p), value):
                                return "the matrices were multiplied in the wrong order: A B is not B A"
                            if true(Arr(p.m, p.n, [_mul(x, y) for x, y in zip(p.e, q.e)]), value):
                                return "it was multiplied entry by entry; a matrix product takes each row times each column"
                if k[:2] == ("call", "inv") or k[0] == "^" and k[2] == MINUS:
                    m = self._try(k[2][0] if k[0] == "call" else k[1])
                    if isinstance(m, Arr) and m.m == m.n and m.m < 4:
                        d = _det(m)
                        for value in (b, a):
                            if true(_adjugate(m), value):
                                return "the division by the determinant is missing"
                            if m.m == 2:
                                for e, words in (((m[1, 1], m[0, 1], m[1, 0], m[0, 0]), "the two entries off the diagonal change their sign"),
                                                 ((m[0, 0], _neg(m[0, 1]), _neg(m[1, 0]), m[1, 1]), "the two entries on the diagonal swap places")):
                                    if true(Arr(2, 2, e), value) or true(Arr(2, 2, [_div(x, d) for x in e]), value):
                                        return f"in the inverse of a 2x2 matrix {words}"
                            if m.m == 3 and true(_adjugate(m).T.each(lambda x: _div(x, d)), value):
                                return "the matrix of cofactors still has to be transposed"
            for name, m in self.arrays.items():
                if m.m == m.n == a.m == a.n and self._plain_matrix_of(("sym", name)) is not None and true(a.each(lambda x: _mul(x, _det(m))), b):
                    return f"the division by the determinant of {name} is missing"
            for k in nodes:
                if k[:2] == ("call", "hat") or k[0] == "/":
                    n = self._try(k[2][0]) if k[0] == "call" else self._try(k[1])
                    if isinstance(n, Arr) and n.line and (true(n, b) or true(n, a)):
                        return "it still has to be divided by its length"
            return ""
        if isinstance(a, Arr) or isinstance(b, Arr):
            return ""
        for k in nodes:
            if k[:2] in (("call", "det"), ("call", "abs")):
                m = self._try(k[2][0])
                if isinstance(m, Arr) and (m.m, m.n) == (2, 2):
                    wrong = _add(_mul(m[0, 0], m[1, 1]), _mul(m[0, 1], m[1, 0]))
                    if true(wrong, b) or true(wrong, a):
                        return "a determinant is a d − b c, with a minus"
                if isinstance(m, Arr) and (m.m, m.n) == (3, 3):
                    wrong = _add(_add(_mul(m[0, 0], _det(_minor(m, 0, 0))), _mul(m[0, 1], _det(_minor(m, 0, 1)))), _mul(m[0, 2], _det(_minor(m, 0, 2))))
                    if true(wrong, b) or true(wrong, a):
                        return "the middle term of the determinant has a minus"
            v = self._try(k[2][0]) if k[:2] in (("call", "norm"), ("call", "abs")) else self._try(k) if k[0] == "sym" and k[1] in self.arrays else None
            if isinstance(v, Arr) and v.line:
                total, square = ZERO, ZERO
                for x in v.e:
                    total, square = _add(total, x), _add(square, _mul(x, x))
                for value in (a, b):
                    if true(total, value) or true(_fn("abs", total), value):
                        return "the length is the root of the sum of the squares, not the sum of the components"
                    if true(square, value):
                        return "the square root is missing"
            if k[:2] == ("call", "dot") or k[0] == "*":
                p, q = (self._try(x) for x in (k[2] if k[0] == "call" else k[1:]))
                if isinstance(p, Arr) and isinstance(q, Arr) and p.line and q.line and len(p.e) == len(q.e):
                    for signs in itertools.product((1, -1), repeat=len(p.e)):
                        if -1 in signs:
                            total = ZERO
                            for s, x, y in zip(signs, p.e, q.e):
                                total = _add(total, _mul(x, y) if s > 0 else _neg(_mul(x, y)))
                            if any(true(total, v) for v in (a, b)):
                                at = [i for i, s in enumerate(signs) if s < 0]
                                return ("a sign in the dot product: the product of the " + " and ".join(
                                    f"{AXES[i]}" if len(p.e) <= 3 else f"{i + 1}." for i in at) + " components") if len(at) == 1 else "signs in the dot product"
        return ""


def other_is(checker: VectorChecker, product, side, source) -> bool:
    """Is this side of the line the product itself, or a symbol that stands for it?"""
    return side == product or any(product == s for s in source[2:]) and side[0] in ("sym", "*")
