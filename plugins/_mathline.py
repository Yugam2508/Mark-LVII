"""
plugins/_mathline.py — one line of written working, as a tree.

    parse("v^2 = u^2 + 2 a s", {"u", "v", "a", "s"})
    parse("x = 2 or x = 3")
    parse("E = 0.5 * 2.0[kg] * (3[m/s])^2")

plugins/_working.py calculates with the tree and plugins/_formula.py draws it, so the formula on the screen is
always the one that was checked.

How a line is written: + - * / ^, brackets, a space for "times" (2 a s). A UNIT GOES IN SQUARE BRACKETS after its
number, 3[kg], because m alone is a mass as often as a metre. Greek letters by name or as themselves (theta, θ).
sqrt(x), sin(x), ln(x), exp(x), abs(x), log(x) (base 10), n! and the functions in FUNCS. pi, and e when no symbol
is called e. diff(y, x) is dy/dx, diff(y, x, 2) the second derivative, int(f, x) and int(f, x, a, b) integrals,
sum(f, n, 1, 10) a sum. ± gives both signs. = < > <= >= ≈ != can be chained; "or", "and" join statements.

Vectors and matrices, when the problem has them (a symbol with a "shape", or vec( or mat( in the line):
vec(1, 2, 3), mat(1, 2; 3, 4), 3 i_hat - k_hat, a · b or dot(a, b), a × b or cross(a, b), |a|, det(A), A^T, A^(-1),
tr(A), hat(a), angle(a, b), eye(3). They are all ("call", name, args); a matrix is ("call", "mat", (row, ...)) with
("call", "row", (a, b, ...)). plugins/_vectors.py gives them their meaning.

The nodes, all plain tuples:

    ("num", "3.0")                 the text as written, so its significant figures are still known
    ("sym", "v_0")                 a symbol; also ("sym", "pi") and ("sym", "e")
    ("unit", node, "m/s^2")        a value with its unit, in the syntax of plugins/_units.py
    ("neg", a) ("fact", a)
    ("+", a, b) ("-", a, b) ("*", a, b) ("/", a, b) ("^", a, b) ("±", a, b)
    ("call", "sin", (a, ...))
    ("rel", (e0, e1, ...), ("=", ...))      a bare expression has one part and no signs
    ("or", (rel, ...)) ("and", (rel, ...))
"""
from __future__ import annotations

import re
import unicodedata

MAX_CHARS, MAX_DEPTH = 600, 60

# name -> (fewest, most) arguments
FUNCS = {
    **{f: (1, 1) for f in "sqrt cbrt exp ln log2 sin cos tan sec csc cot asin acos atan sinh cosh tanh asinh acosh atanh "
                          "abs sign floor ceil normcdf normpdf norminv".split()},
    "log": (1, 2),                                       # log(x), log(x, base)
    "atan2": (2, 2), "comb": (2, 2), "perm": (2, 2),
    **{f: (1, 60) for f in ("min", "max", "mean", "var", "sd")},
    "bs_call": (5, 6), "bs_put": (5, 6),                 # S, K, T in years, r, sigma, q
    "diff": (2, 3), "int": (2, 4), "sum": (4, 4), "prod": (4, 4),
}
VECTOR_FUNCS = {"vec": (1, 12), "mat": (1, 12), "dot": (2, 2), "cross": (2, 2), "angle": (2, 2),
                **{f: (1, 1) for f in ("norm", "det", "inv", "transpose", "tr", "hat", "eye")}}
VECTOR_ALIASES = {"vector": "vec", "matrix": "mat", "mag": "norm", "magnitude": "norm", "trace": "tr", "inverse": "inv", "unit": "hat", "identity": "eye"}
ALIASES = {"arcsin": "asin", "arccos": "acos", "arctan": "atan", "log10": "log", "log_10": "log", "log_2": "log2", "cosec": "csc", "integral": "int",
           "derivative": "diff", "ncr": "comb", "npr": "perm", "N": "normcdf", "Phi": "normcdf", "std": "sd"}
GREEK = dict(zip("αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ",
                 "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi chi "
                 "psi omega Gamma Delta Theta Lambda Xi Pi Sigma Phi Psi Omega".split()))
CONSTANTS = ("pi", "e")
_SUP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺ⁿ", "0123456789-+n")
_SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_RELS = {"=": "=", "==": "=", "<": "<", ">": ">", "<=": "<=", "≤": "<=", ">=": ">=", "≥": ">=", "≈": "≈", "~": "≈", "!=": "!=", "≠": "!="}
_TOKEN = re.compile(r"""
    (?P<num>(?:\d+(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)
  | (?P<unit>\[[^\[\]]*\])
  | (?P<rel><=|>=|==|!=|[=<>≤≥≈~≠])
  | (?P<op>\*\*|\+/-|[-+*/^()!,;±|§¤])
  | (?P<name>[A-Za-z][A-Za-z0-9]*(?:_(?:\{[A-Za-z0-9 ,]+\}|[A-Za-z0-9]+))*'*)
  | (?P<ws>\s+)
""", re.X)


class LineError(ValueError):
    """Said to the user or the model as it stands."""


def has_vectors(text: str, symbols=()) -> bool:
    return isinstance(symbols, dict) and any(isinstance(i, dict) and i.get("shape") for i in symbols.values()) \
        or bool(re.search(r"\b(?:vec|mat|vector|matrix)\s*\(|[A-Za-z]_?hat\b", str(text or "")))


def _lists(t: str) -> str:
    """[1, 2, 3] is a vector and [[1, 2], [3, 4]] or [1, 2; 3, 4] a matrix: a unit never has a comma."""
    def rows(m):
        return " mat(" + "; ".join(re.findall(r"\[([^\[\]]*)\]", m[0])) + ")"
    t = t.replace("⟨", " vec(").replace("⟩", ")")
    t = re.sub(r"\[\s*\[[^\[\]]*\](?:\s*,?\s*\[[^\[\]]*\])*\s*\]", rows, t)
    t = re.sub(r"\[([^\[\]]*;[^\[\]]*)\]", r" mat(\1)", t)
    return re.sub(r"\[([^\[\]]*,[^\[\]]*)\]", r" vec(\1)", t)


def _clean(text: str, vectors: bool = False) -> str:
    t = str(text or "").strip().strip("$").strip().rstrip(".;")
    if len(t) > MAX_CHARS:
        raise LineError("that line is too long; give one step at a time")
    if vectors:
        t = re.sub(r"([A-Za-z])\u0302", r"\1_hat", _lists("".join(unicodedata.normalize("NFD", c) if ord(c) > 127 else c for c in t)).replace("ᵀ", "^T").replace("\u20d7", "").replace("‖", "||"))
        t = re.sub(r"\|\|([^|]+)\|\|", r"|\1|", t)
        t = t.replace("∠", " angle")
        t = re.sub(r"(?<=\d)\s*×\s*(?=10\s*(?:\^|[⁰¹²³⁴⁵⁶⁷⁸⁹⁻]))", "*", t)
        t = re.sub("[·⋅∙]", " § ", t).replace("×", " ¤ ")                 # these two are more than "times" between vectors
    t = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺ⁿ]+", lambda m: "^(" + m[0].translate(_SUP) + ")", t)
    t = re.sub(r"(?<=[A-Za-zα-ωΑ-Ω])[₀₁₂₃₄₅₆₇₈₉]+", lambda m: "_" + m[0].translate(_SUB), t)
    for a, b in (("×", "*"), ("·", "*"), ("⋅", "*"), ("∙", "*"), ("÷", "/"), ("−", "-"), ("–", "-"), ("√", " sqrt "), ("½", "(1/2)"),
                 ("¼", "(1/4)"), ("∞", " inf "), ("∫", " int "), ("∑", " sum "), ("’", "'"), ("′", "'"), ("µ", "μ"), ("°", "[deg]")):
        t = t.replace(a, b)
    inside = re.split(r"(\[[^\]]*\])", t)                                   # μm in a unit is not mu times m
    t = "".join(p if p.startswith("[") else re.sub("|".join(GREEK), lambda m: f" {GREEK[m[0]]}", p) for p in inside)
    return re.sub(r"(?<![\w.^])(\d+\.?\d*)\s*\*\s*10\s*\^\s*(?:\(\s*([+-]?\d+)\s*\)|([+-]?\d+))(?!\s*[\^!.\d])",
                  lambda m: f"{m[1]}e{m[2] or m[3]}", t)


def _tokens(text: str, vectors: bool = False) -> list[tuple[str, str]]:
    out, i = [], 0
    while i < len(text):
        m = _TOKEN.match(text, i)
        if not m:
            raise LineError(f"I can't read '{text[i:i + 12]}'")
        i, kind, v = m.end(), m.lastgroup, m[0]
        if kind == "ws":
            continue
        if kind == "name":
            v = v.replace("{", "").replace("}", "").replace(" ", "").replace(",", "")
            if v.lower() in ("or", "and"):
                kind, v = "join", v.lower()
        out.append((kind, {"**": "^", "+/-": "±", **({} if vectors else {";": ","})}.get(v, v)))
    return out


class _Parser:
    def __init__(self, tokens, symbols, vectors=False):
        self.t, self.i, self.symbols, self.depth, self.bars = tokens, 0, set(symbols or ()), 0, 0
        self.vectors = vectors
        self.funcs = {**FUNCS, **VECTOR_FUNCS} if vectors else FUNCS
        self.aliases = {**ALIASES, **VECTOR_ALIASES} if vectors else ALIASES

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ("", "")

    def take(self, value: str = "") -> str:
        kind, v = self.peek()
        if value and v != value:
            raise LineError(f"expected '{value}'" + (f" before '{v}'" if v else " at the end"))
        self.i += 1
        return v

    # ── statements ──
    def line(self):
        parts, joins = [self.relation()], set()
        while self.peek()[0] == "join" or self.peek()[1] in (",", ";"):
            joins.add("or" if self.take() == "or" else "and")
            if self.peek()[0] == "join":
                joins = (joins - {"and"}) | {self.take()}
            parts.append(self.relation())
        if self.i < len(self.t):
            raise LineError(f"unexpected '{self.peek()[1]}'")
        if len(parts) == 1:
            return parts[0]
        if len(joins) > 1:
            if joins == {"or", "and"} and not any(v == "and" for k, v in self.t if k == "join"):
                joins = {"or"}                                             # "x = 1, 2 or 3"
            else:
                raise LineError("one line can't mix 'and' with 'or'")
        first = parts[0]
        if joins == {"or"} and first[2] == ("=",):                         # "x = 2 or 3"
            parts = [first] + [p if p[2] else ("rel", (first[1][0], p[1][0]), ("=",)) for p in parts[1:]]
        return (joins.pop(), tuple(parts))

    def relation(self):
        exprs, ops = [self.expr()], []
        while self.peek()[0] == "rel":
            ops.append(_RELS[self.take()])
            exprs.append(self.expr())
        return ("rel", tuple(exprs), tuple(ops))

    # ── expressions ──
    def expr(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise LineError("that is nested too deeply")
        if self.peek()[1] == "±":
            self.take()
            node = ("±", ("num", "0"), self.term())
        else:
            node = self.term()
        while self.peek()[1] in ("+", "-", "±"):
            node = (self.take(), node, self.term())
        self.depth -= 1
        return node

    def _starts_factor(self) -> bool:
        kind, v = self.peek()
        return kind in ("num", "name") or v == "(" or v == "|" and not self.bars

    def term(self):
        node = self.unary()
        while True:
            if self.peek()[1] in ("*", "/"):
                node = (self.take(), node, self.unary())
            elif self.peek()[1] in ("§", "¤"):
                node = ("call", "dot" if self.take() == "§" else "cross", (node, self.unary()))
            elif self._starts_factor():
                node = ("*", node, self.power())
            else:
                return node

    def unary(self):
        if self.peek()[1] in ("-", "+"):
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise LineError("that is nested too deeply")
            sign = self.take()
            node = self.unary()
            self.depth -= 1
            return ("neg", node) if sign == "-" else node
        return self.power()

    def power(self):
        node = self.postfix(self.atom())
        if self.peek()[1] == "^":
            self.take()
            if self.vectors and self.peek()[1] in ("T", "t") and "T" not in self.symbols:
                self.take()
                node = ("call", "transpose", (node,))
                if self.peek()[1] == "^" or self.peek()[0] == "unit":
                    return self.power_of(node)
            else:
                node = ("^", node, self.unary())
        return node

    def power_of(self, node):
        node = self.postfix(node)
        if self.peek()[1] == "^":
            self.take()
            node = ("^", node, self.unary())
        return node

    def postfix(self, node):
        while self.peek()[0] == "unit" or self.peek()[1] == "!":
            v = self.take()
            if v == "!":
                node = ("fact", node)
            elif v[1:-1].strip():
                node = ("unit", node, v[1:-1].strip())
        return node

    def atom(self):
        kind, v = self.peek()
        if kind == "num":
            return ("num", self.take().replace(",", ""))
        if v == "(":
            self.take()
            bars, self.bars = self.bars, 0
            node = self.expr()
            if self.vectors and self.peek()[1] == ",":                     # (1, 2, 3)
                parts = [node]
                while self.peek()[1] == ",":
                    self.take()
                    parts.append(self.expr())
                node = ("call", "vec", tuple(parts))
            self.bars = bars
            self.take(")")
            return node
        if v == "|":
            self.take()
            self.bars += 1
            node = self.expr()
            self.bars -= 1
            self.take("|")
            return ("call", "abs", (node,))
        if kind == "name":
            self.take()
            return self.name(v)
        raise LineError("the line ends too early" if not v else f"unexpected '{v}'")

    def name(self, v: str):
        if v in self.symbols:
            return ("sym", v)
        if self.vectors and re.fullmatch(r"[A-Za-z]+_?hat", v):            # i_hat, n_hat
            return ("call", "hat", (("sym", v[:-3].rstrip("_")),))
        f = self.aliases.get(v, v)
        if f not in self.funcs and f.lower() in self.funcs and len(f) > 1:
            f = f.lower()
        if f in VECTOR_FUNCS and f in self.funcs and self.peek()[1] != "(" and f not in ("det", "tr"):
            return ("sym", v)
        if f in self.funcs and (v not in ALIASES or len(v) > 1 or self.peek()[1] == "("):
            return self.call(f)
        if v in CONSTANTS or v == "inf":
            return ("sym", v)
        return self.split(v)

    def split(self, v: str):
        """'as' is a times s when those are the symbols; otherwise it is a name of its own."""
        def cut(rest: str):
            if not rest:
                return []
            for n in range(len(rest), 0, -1):
                if rest[:n] in self.symbols:
                    tail = cut(rest[n:])
                    if tail is not None:
                        return [rest[:n]] + tail
            return None
        parts = cut(v) or [v]
        node = ("sym", parts[0])
        for i, p in enumerate(parts[1:], 1):
            last = ("sym", p)
            if i == len(parts) - 1 and self.peek()[1] == "^":               # as^2 is a times s squared
                self.take()
                last = ("^", last, self.unary())
            node = ("*", node, last)
        return node

    def call(self, f: str):
        lo, hi = self.funcs[f]
        power = None
        if self.peek()[1] == "^":                                          # sin^2(x)
            self.take()
            power = self.unary()
            if power == ("neg", ("num", "1")) and f in ("sin", "cos", "tan"):
                f, power = "a" + f, None
        if self.peek()[1] == "(":
            self.take()
            bars, self.bars = self.bars, 0
            args = [self.expr()]
            rows = [args]
            while self.peek()[1] == "," or self.peek()[1] == ";":
                if self.take() == ";" and f == "mat":
                    rows.append([])
                rows[-1].append(self.expr())
            if f == "mat":
                if len({len(row) for row in rows}) > 1:
                    raise LineError("the rows of that matrix don't have the same length")
                args = [("call", "row", tuple(row)) for row in rows]
            self.bars = bars
            self.take(")")
        elif hi == 1 or f == "log":                                        # sin 2x, sqrt 2, ln x
            args = [self.power()]
            while f != "sqrt" and args[0][0] in ("num", "*") and self.peek()[0] in ("num", "name") and ALIASES.get(self.peek()[1], self.peek()[1]) not in FUNCS:
                args[0] = ("*", args[0], self.power())
        else:
            raise LineError(f"{f} needs its values in brackets")
        if not lo <= len(args) <= hi:
            raise LineError(f"{f} takes {lo if lo == hi else f'{lo} to {hi}'} values")
        if f in ("diff", "int", "sum", "prod"):
            if args[1][0] != "sym":
                raise LineError(f"the second value of {f} is the variable, e.g. {f}(x^2, x)")
            if f == "int" and len(args) == 3:
                raise LineError("an integral has both limits or none")
        node = ("call", f, tuple(args))
        return ("^", node, power) if power else node


def parse(text: str, symbols=()) -> tuple:
    """The tree of one line; LineError says what can't be read. `symbols` are the names the problem uses: they decide
    whether 'as' is a times s, and whether e is a charge."""
    vectors = has_vectors(text, symbols)
    tokens = _tokens(_clean(text, vectors), vectors)
    if not tokens:
        raise LineError("there is nothing on that line")
    return _Parser(tokens, symbols, vectors).line()


def names(node) -> set[str]:
    """The symbols a tree uses, without pi, e and inf unless they are the problem's own."""
    if node[0] == "sym":
        return {node[1]}
    if node[0] == "num":
        return set()
    out: set[str] = set()
    for part in node[1:]:
        for n in (part if isinstance(part, tuple) and part and isinstance(part[0], tuple) else (part,)):
            if isinstance(n, tuple) and n:
                out |= names(n)
    if node[0] == "call" and node[1] in ("int", "sum", "prod") and len(node[2]) == 4:
        inner = names(node[2][0]) - names(node[2][1])                       # the running variable is not a symbol of the line
        out = inner | names(node[2][2]) | names(node[2][3])
    return out
