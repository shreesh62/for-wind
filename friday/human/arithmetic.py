"""Verbal arithmetic -> a plain expression a calculator GUI can type.

"17.5 percent of 8640 plus the square root of 529" is everyday
speech, not a model-planning problem: convert it deterministically
to ``((17.5/100)*8640)+23`` with a safe AST evaluation for the
expected result.  Square roots are folded to their numeric value
(exact for perfect squares) because the standard calculator mode
has no typeable sqrt operator; percent-of keeps its structure so
the display shows the work.  Anything outside the grammar returns
None -- never a guessed expression.
"""
from __future__ import annotations

import ast
import math
import operator as _op
import re
from typing import Optional, Tuple

_NUM = r"[0-9]+(?:\.[0-9]+)?"
_WORD_NUM = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000,
}

_TOKEN_RE = re.compile(
    r"\s*(?:(?P<num>[0-9]+(?:\.[0-9]+)?)"
    r"|(?P<word>[a-z]+)"
    r"|(?P<sym>[+\-*/()%^]))", re.IGNORECASE)


def _fmt(value: float) -> str:
    if isinstance(value, float) and value.is_integer() \
            and abs(value) < 1e15:
        return str(int(value))
    return repr(round(float(value), 10)).rstrip("0").rstrip(".")


class _Parser:
    """Recursive descent over verbal/symbolic arithmetic.

    expr   := term (('+'|'-'|'plus'|'minus') term)*
    term   := factor (('*'|'/'|'times'|'divided by'|...) factor)*
    factor := primary ('percent of' primary | '%' | 'squared' |
              'cubed')*
    primary:= number | word-number | '(' expr ')' |
              ('square root of'|'sqrt') primary |
              ('-'|'negative') primary
    """

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def _peek(self, offset=0):
        i = self.pos + offset
        return self.tokens[i] if i < len(self.tokens) else None

    def _eat(self, *words):
        tok = self._peek()
        if tok is not None and tok in words:
            self.pos += 1
            return True
        return False

    def parse(self) -> Optional[str]:
        if not self.tokens:
            return None
        out = self._expr()
        if out is None or self.pos != len(self.tokens):
            return None
        return out

    def _expr(self):
        left = self._term()
        if left is None:
            return None
        while True:
            if self._eat("+", "plus", "add"):
                right = self._term()
                if right is None:
                    return None
                left = f"({left}+{right})"
            elif self._eat("-", "minus", "subtract"):
                right = self._term()
                if right is None:
                    return None
                left = f"({left}-{right})"
            else:
                return left

    def _term(self):
        left = self._factor()
        if left is None:
            return None
        while True:
            if self._eat("*", "x", "times", "multiplied"):
                self._eat("by")
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}*{right})"
            elif self._eat("/", "divided"):
                self._eat("by")
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}/{right})"
            elif self._eat("over"):
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}/{right})"
            else:
                return left

    def _factor(self):
        left = self._primary()
        if left is None:
            return None
        while True:
            if self._peek() in ("percent", "%") \
                    and self._peek(1) == "of":
                self.pos += 2
                base = self._primary()
                if base is None:
                    return None
                left = f"(({left}/100)*{base})"
            elif self._eat("%", "percent"):
                left = f"({left}/100)"
            elif self._eat("squared"):
                left = f"({left}*{left})"
            elif self._eat("cubed"):
                left = f"({left}*{left}*{left})"
            elif self._eat("^"):
                exp = self._primary()
                if exp is None:
                    return None
                # Calculator standard mode has no typeable power
                # key; fold small integer powers by repetition.
                try:
                    n = int(float(exp))
                except ValueError:
                    return None
                if str(n) != exp.strip("()") or not 0 <= n <= 6:
                    return None
                left = "(" + "*".join([left] * n) + ")" \
                    if n else "1"
            else:
                return left

    def _primary(self):
        tok = self._peek()
        if tok is None:
            return None
        if tok in ("-", "negative", "minus"):
            self.pos += 1
            inner = self._primary()
            return f"(-{inner})" if inner is not None else None
        if tok == "+":
            self.pos += 1
            return self._primary()
        if tok == "(":
            self.pos += 1
            inner = self._expr()
            if inner is None or not self._eat(")"):
                return None
            return f"({inner})"
        if tok in ("sqrt",) or (
                tok == "square" and self._peek(1) == "root"):
            self.pos += 1 if tok == "sqrt" else 2
            self._eat("of")
            inner = self._primary()
            if inner is None:
                return None
            value = evaluate(inner)
            if value is None or value < 0:
                return None
            return _fmt(math.sqrt(value))
        if tok == "cube" and self._peek(1) == "root":
            self.pos += 2
            self._eat("of")
            inner = self._primary()
            if inner is None:
                return None
            value = evaluate(inner)
            if value is None:
                return None
            root = math.copysign(abs(value) ** (1 / 3), value)
            return _fmt(root)
        if re.fullmatch(_NUM, tok):
            self.pos += 1
            return tok
        if tok in _WORD_NUM:
            # Simple word numbers, incl. "twenty five" and
            # "two hundred" / "three thousand" compounds.
            total = 0
            current = 0
            seen = False
            while self._peek() in _WORD_NUM:
                word = self._peek()
                self.pos += 1
                seen = True
                n = _WORD_NUM[word]
                if n == 100:
                    current = (current or 1) * 100
                elif n == 1000:
                    total += (current or 1) * 1000
                    current = 0
                else:
                    current += n
            return str(total + current) if seen else None
        return None


def evaluate(expr: str) -> Optional[float]:
    """Safe AST evaluation of a plain +-*/() expression."""
    if not isinstance(expr, str) or len(expr) > 300:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, MemoryError,
            RecursionError):
        return None
    if sum(1 for _ in ast.walk(tree)) > 200:
        return None
    ops = {ast.Add: _op.add, ast.Sub: _op.sub,
           ast.Mult: _op.mul, ast.Div: _op.truediv,
           ast.USub: _op.neg, ast.UAdd: _op.pos}

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) \
                and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            if abs(node.value) > 1e15:
                raise ValueError("too large")
            return float(node.value)
        if isinstance(node, ast.BinOp) \
                and type(node.op) in ops:
            return ops[type(node.op)](
                walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) \
                and type(node.op) in ops:
            return ops[type(node.op)](walk(node.operand))
        raise ValueError("unsupported")

    try:
        value = walk(tree)
    except Exception:
        return None
    return value if math.isfinite(value) else None


def verbal_arithmetic(text: str) -> Optional[Tuple[str, str]]:
    """(typeable_expression, expected_result) or None.

    Accepts verbal ("25 percent of 80 plus 10", "square root of
    144 divided by 3") and symbolic ("(2+3)*4") arithmetic, and
    nothing else: leftover words refuse the whole conversion.
    """
    if not isinstance(text, str):
        return None
    raw = " ".join(text.strip().lower().split()).strip(" .?!")
    raw = re.sub(r"^(?:the\s+)?(?:answer\s+to\s+)?", "", raw)
    if not raw or len(raw) > 300:
        return None
    tokens = []
    pos = 0
    while pos < len(raw):
        m = _TOKEN_RE.match(raw, pos)
        if not m or m.end() == pos:
            return None
        pos = m.end()
        tokens.append((m.group("num") or m.group("word")
                       or m.group("sym")).lower())
    # Filler that carries no operation.
    tokens = [t for t in tokens if t not in ("the", "a", "an")]
    expr = _Parser(tokens).parse()
    if expr is None:
        return None
    value = evaluate(expr)
    if value is None:
        return None
    return expr, _fmt(value)
