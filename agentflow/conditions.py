"""A tiny, safe expression language for step ``when:`` conditions.

Supported, nothing more:

* comparisons: ``==  !=  <  <=  >  >=`` and ``contains`` / ``not contains``
* boolean ops: ``and``, ``or``, ``not`` (with parentheses)
* literals: strings (single or double quoted), numbers, ``true``/``false``
* variables: dotted paths such as ``steps.fetch.status`` or ``vars.env``

There is deliberately no ``eval()`` and no function calls: a condition can
only read values from the run context, never execute code or touch the
filesystem. An unparsable or unknown-variable condition is an error, not a
silent ``False``.
"""

from __future__ import annotations

from .templates import TemplateError, lookup

_OPERATORS = ("==", "!=", "<=", ">=", "<", ">", "contains")
_KEYWORDS = {"and", "or", "not", "contains", "true", "false"}


class ConditionError(ValueError):
    """Raised when a ``when:`` expression is invalid."""


def evaluate(expression: str, context: dict) -> bool:
    """Evaluate *expression* against *context*; returns a bool."""
    tokens = _tokenize(expression)
    parser = _Parser(tokens, context)
    result = parser.parse_or()
    if parser.pos != len(tokens):
        raise ConditionError(f"unexpected token in condition: {expression!r}")
    return bool(result)


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

class _Token:
    __slots__ = ("kind", "value")

    def __init__(self, kind: str, value: object) -> None:
        self.kind = kind  # "op" | "word" | "string" | "number" | "lparen" | "rparen"
        self.value = value

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Token({self.kind}, {self.value!r})"


def _tokenize(expression: str) -> list[_Token]:
    tokens: list[_Token] = []
    i = 0
    n = len(expression)
    while i < n:
        ch = expression[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "(":
            tokens.append(_Token("lparen", ch))
            i += 1
            continue
        if ch == ")":
            tokens.append(_Token("rparen", ch))
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            j = i + 1
            buf: list[str] = []
            while j < n and expression[j] != quote:
                if expression[j] == "\\" and j + 1 < n:
                    buf.append(expression[j + 1])
                    j += 2
                else:
                    buf.append(expression[j])
                    j += 1
            if j >= n:
                raise ConditionError(f"unterminated string in condition: {expression!r}")
            tokens.append(_Token("string", "".join(buf)))
            i = j + 1
            continue
        two = expression[i:i + 2]
        if two in ("==", "!=", "<=", ">="):
            tokens.append(_Token("op", two))
            i += 2
            continue
        if ch in "<>":
            tokens.append(_Token("op", ch))
            i += 1
            continue
        if ch.isdigit() or (ch == "-" and i + 1 < n and expression[i + 1].isdigit()):
            j = i
            if expression[j] == "-":
                j += 1
            while j < n and (expression[j].isdigit() or expression[j] == "."):
                j += 1
            raw = expression[i:j]
            try:
                tokens.append(_Token("number", float(raw) if "." in raw else int(raw)))
            except ValueError:
                raise ConditionError(f"bad number in condition: {raw!r}")
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (expression[j].isalnum() or expression[j] in "_."):
                j += 1
            word = expression[i:j]
            if word in _KEYWORDS:
                tokens.append(_Token("op" if word in ("and", "or", "not", "contains") else "word", word))
            else:
                tokens.append(_Token("word", word))
            i = j
            continue
        raise ConditionError(f"unexpected character {ch!r} in condition: {expression!r}")
    return tokens


# ---------------------------------------------------------------------------
# Recursive-descent parser
# ---------------------------------------------------------------------------

class _Parser:
    def __init__(self, tokens: list[_Token], context: dict) -> None:
        self.tokens = tokens
        self.pos = 0
        self.context = context

    def peek(self) -> _Token | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> _Token:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def parse_or(self) -> object:
        left = self.parse_and()
        while (tok := self.peek()) and tok.kind == "op" and tok.value == "or":
            self.take()
            left = bool(left) or bool(self.parse_and())
        return left

    def parse_and(self) -> object:
        left = self.parse_not()
        while (tok := self.peek()) and tok.kind == "op" and tok.value == "and":
            self.take()
            left = bool(left) and bool(self.parse_not())
        return left

    def parse_not(self) -> object:
        tok = self.peek()
        if tok and tok.kind == "op" and tok.value == "not":
            self.take()
            return not bool(self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self) -> object:
        left = self.parse_primary()
        tok = self.peek()
        if tok is not None and tok.kind == "op" and tok.value == "not":
            # "x not contains y"
            self.take()
            nxt = self.peek()
            if nxt is None or nxt.kind != "op" or nxt.value != "contains":
                raise ConditionError("expected 'contains' after 'not' in condition")
            self.take()
            right = self.parse_primary()
            return str(right) not in str(left)
        if tok is None or tok.kind != "op" or tok.value not in _OPERATORS:
            return left
        op = self.take().value
        right = self.parse_primary()
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if op == "contains":
            return str(right) in str(left)
        # Ordered comparisons need numbers (or like-for-like values).
        try:
            if op == "<":
                return left < right  # type: ignore[operator]
            if op == "<=":
                return left <= right  # type: ignore[operator]
            if op == ">":
                return left > right  # type: ignore[operator]
            if op == ">=":
                return left >= right  # type: ignore[operator]
        except TypeError:
            raise ConditionError(
                f"cannot compare {left!r} {op} {right!r}: incompatible types"
            )
        raise ConditionError(f"unknown operator {op!r}")  # pragma: no cover

    def parse_primary(self) -> object:
        tok = self.peek()
        if tok is None:
            raise ConditionError("unexpected end of condition")
        if tok.kind == "lparen":
            self.take()
            value = self.parse_or()
            closing = self.peek()
            if closing is None or closing.kind != "rparen":
                raise ConditionError("missing closing parenthesis in condition")
            self.take()
            return value
        if tok.kind == "string":
            self.take()
            return tok.value
        if tok.kind == "number":
            self.take()
            return tok.value
        if tok.kind == "word":
            self.take()
            if tok.value == "true":
                return True
            if tok.value == "false":
                return False
            try:
                return lookup(self.context, str(tok.value))
            except TemplateError as exc:
                raise ConditionError(str(exc)) from exc
        if tok.kind == "op" and tok.value == "not":
            # "x not contains y": handled by parse_not; a bare "not" here
            # means the caller already consumed one -- treat as negation.
            self.take()
            return not bool(self.parse_primary())
        raise ConditionError(f"unexpected token {tok.value!r} in condition")
