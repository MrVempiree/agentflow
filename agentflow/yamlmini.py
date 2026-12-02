"""A small, safe YAML subset parser (stdlib only).

Supports the subset of YAML that agentflow workflow files use:

* indentation-based nested mappings and sequences (``- item``)
* plain, single-quoted and double-quoted scalars
* block scalars ``|`` (literal) and ``>`` (folded), with ``-``/``+`` chomping
* flow lists ``[a, b]`` and flow maps ``{a: b}``
* ``#`` comments, ``---`` document markers
* scalar typing: ``true``/``false``/``null``/``~``, ints, floats, strings

This is intentionally *not* a full YAML implementation. Anything outside
the subset raises :class:`YamlError` with a line number instead of being
silently mis-parsed. Workflow files that need full YAML should be validated
with ``agentflow validate`` -- the error message points at the offending line.
"""

from __future__ import annotations

import re


class YamlError(ValueError):
    """Raised when a workflow file is not valid YAML (subset)."""


def parse(text: str) -> object:
    """Parse *text* (the YAML subset) into Python objects."""
    lines = _logical_lines(text)
    if not lines:
        return None
    parser = _Parser(lines)
    value = parser.parse_block(0)
    parser.expect_end()
    return value


# ---------------------------------------------------------------------------
# Line preparation
# ---------------------------------------------------------------------------

class _Line:
    __slots__ = ("indent", "text", "number")

    def __init__(self, indent: int, text: str, number: int) -> None:
        self.indent = indent
        self.text = text
        self.number = number


def _logical_lines(text: str) -> list[_Line]:
    """Split *text* into significant lines, dropping blanks and comments.

    Lines inside a block scalar (``|`` / ``>``) are kept verbatim -- a line
    starting with ``#`` or a blank line there is content, not a comment.
    """
    out: list[_Line] = []
    raw_lines = text.splitlines()
    i = 0
    block_parent: int | None = None  # indent content must exceed, or None
    while i < len(raw_lines):
        raw = raw_lines[i]
        i += 1
        if raw.strip() == "":
            if block_parent is not None:
                # Blank line inside a block scalar is content.
                out.append(_Line(block_parent + 1, "", i))
            continue
        indent = len(raw) - len(raw.lstrip(" \t"))
        if "\t" in raw[:indent]:
            raise YamlError(f"line {i}: tabs are not allowed for indentation")
        if block_parent is not None:
            if indent > block_parent:
                # Block scalar content: keep verbatim, no comment handling.
                out.append(_Line(indent, raw[indent:].rstrip(), i))
                continue
            block_parent = None
        if raw.lstrip().startswith("#"):
            continue
        if raw.strip() in ("---", "..."):
            continue
        content = raw[indent:]
        # Strip a trailing comment that is not inside quotes.
        content = _strip_comment(content)
        if content.strip() == "":
            continue
        out.append(_Line(indent, content.rstrip(), i))
        # A line ending in a block-scalar header opens a block: the lines
        # that follow (more indented than the key) are literal content.
        if _BLOCK_HEADER_RE.search(content.rstrip()):
            # For "- key: |" the key column is two past the dash.
            key_indent = indent + 2 if content.startswith("- ") else indent
            block_parent = key_indent
    return out


_BLOCK_HEADER_RE = re.compile(r":\s*[|>][+-]?\s*$")


def _strip_comment(content: str) -> str:
    in_single = in_double = False
    j = 0
    while j < len(content):
        ch = content[j]
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            if j == 0 or content[j - 1] != "\\":
                in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if j == 0 or content[j - 1] in (" ", "\t"):
                return content[:j]
        j += 1
    return content


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

class _Parser:
    def __init__(self, lines: list[_Line]) -> None:
        self.lines = lines
        self.pos = 0

    # -- helpers ------------------------------------------------------------
    def peek(self) -> _Line | None:
        return self.lines[self.pos] if self.pos < len(self.lines) else None

    def next(self) -> _Line:
        line = self.lines[self.pos]
        self.pos += 1
        return line

    def expect_end(self) -> None:
        if self.pos < len(self.lines):
            line = self.lines[self.pos]
            raise YamlError(f"line {line.number}: unexpected content: {line.text!r}")

    # -- block parsing ------------------------------------------------------
    def parse_block(self, min_indent: int) -> object:
        line = self.peek()
        if line is None:
            return None
        if line.indent < min_indent:
            return None
        if line.text.startswith("- ") or line.text == "-":
            return self.parse_sequence(line.indent)
        return self.parse_mapping(line.indent)

    def parse_sequence(self, indent: int) -> list:
        items: list = []
        while True:
            line = self.peek()
            if line is None or line.indent != indent:
                break
            if not (line.text.startswith("- ") or line.text == "-"):
                break
            self.next()
            rest = line.text[1:].lstrip(" ")
            if rest == "":
                # Nested block on the following lines.
                value = self.parse_block(indent + 1)
                items.append(value)
            else:
                items.append(self._parse_inline_or_nested(rest, line, indent))
        return items

    def _parse_inline_or_nested(self, rest: str, line: _Line, indent: int) -> object:
        """Parse ``- key: value`` style: the item starts a mapping inline.

        The mapping's keys live at the column after ``- `` (indent + 2);
        following lines at that column are further keys of the same item.
        """
        key, sep, value = _split_key(rest)
        if not sep:
            return _parse_scalar(rest, line.number)
        mapping_indent = indent + 2
        result = {key: self._parse_mapping_entry(key, value, line, mapping_indent)}
        nxt = self.peek()
        if (
            nxt is not None
            and nxt.indent == mapping_indent
            and not (nxt.text.startswith("- ") or nxt.text == "-")
        ):
            rest = self.parse_mapping(mapping_indent)
            for extra_key in rest:
                if extra_key in result:
                    raise YamlError(
                        f"line {line.number}: duplicate key {extra_key!r}")
            result.update(rest)
        return result

    def parse_mapping(self, indent: int) -> dict:
        result: dict = {}
        while True:
            line = self.peek()
            if line is None or line.indent != indent:
                break
            if line.text.startswith("- ") or line.text == "-":
                break
            key, sep, value = _split_key(line.text)
            if not sep:
                raise YamlError(
                    f"line {line.number}: expected 'key: value', got {line.text!r}"
                )
            if key in result:
                # A repeated key used to overwrite the first value
                # silently -- usually a copy/paste typo that then runs
                # with the wrong value. Reject it instead.
                raise YamlError(
                    f"line {line.number}: duplicate key {key!r}")
            self.next()
            result[key] = self._parse_mapping_entry(key, value, line, indent)
        return result

    def _parse_mapping_entry(self, key: str, value: str, line: _Line, indent: int) -> object:
        if value in ("|", ">", "|-", ">-", "|+", ">+"):
            return self._parse_block_scalar(value, indent)
        if value != "":
            return _parse_scalar(value, line.number)
        nxt = self.peek()
        if nxt is None or nxt.indent <= indent:
            return None
        if nxt.text.startswith("- ") or nxt.text == "-":
            return self.parse_sequence(nxt.indent)
        return self.parse_mapping(nxt.indent)

    def _parse_block_scalar(self, header: str, parent_indent: int) -> str:
        style = header[0]
        chomp = header[1] if len(header) > 1 else ""
        collected: list[str] = []
        block_indent: int | None = None
        while True:
            line = self.peek()
            if line is None:
                break
            if line.text == "":
                # Blank line inside the block scalar is content.
                self.next()
                collected.append("")
                continue
            if line.indent <= parent_indent:
                break
            if block_indent is None:
                block_indent = line.indent
            if line.indent < block_indent:
                break
            self.next()
            collected.append(" " * (line.indent - block_indent) + line.text)
        # Clip chomping: trailing blank lines collapse to a single newline.
        while collected and collected[-1] == "":
            collected.pop()
        if style == "|":
            body = "\n".join(collected)
        else:  # folded
            body = " ".join(collected)
        if chomp == "-":
            return body
        if chomp == "+":
            return body + "\n"
        return body + "\n" if collected else ""


# ---------------------------------------------------------------------------
# Scalars
# ---------------------------------------------------------------------------

def _split_key(text: str) -> tuple[str, str, str]:
    """Split ``key: value`` at the first top-level ``: `` (or trailing ``:``)."""
    in_single = in_double = False
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            if i == 0 or text[i - 1] != "\\":
                in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == ":" and depth == 0:
                if i + 1 == len(text):
                    return text[:i].strip(), ":", ""
                if text[i + 1] == " ":
                    return text[:i].strip(), ": ", text[i + 2:].strip()
        i += 1
    return text, "", ""


def _parse_scalar(text: str, lineno: int) -> object:
    text = text.strip()
    if text == "":
        return None
    if text.startswith("[") and text.endswith("]"):
        return _parse_flow_list(text, lineno)
    if text.startswith("{") and text.endswith("}"):
        return _parse_flow_map(text, lineno)
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return _parse_double_quoted(text, lineno)
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    low = text.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("null", "~"):
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    if text[0] in "\"'":
        raise YamlError(f"line {lineno}: unterminated quoted scalar: {text!r}")
    return text


def _parse_double_quoted(text: str, lineno: int) -> str:
    inner = text[1:-1]
    out: list[str] = []
    i = 0
    while i < len(inner):
        ch = inner[i]
        if ch == "\\" and i + 1 < len(inner):
            nxt = inner[i + 1]
            mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "0": "\0"}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            raise YamlError(f"line {lineno}: unsupported escape \\{nxt}")
        out.append(ch)
        i += 1
    return "".join(out)


def _split_flow(text: str, lineno: int) -> list[str]:
    """Split the inside of ``[...]`` / ``{...}`` on top-level commas."""
    parts: list[str] = []
    depth = 0
    in_single = in_double = False
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            if i == 0 or text[i - 1] != "\\":
                in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append(text[start:i])
                start = i + 1
        i += 1
    tail = text[start:]
    if tail.strip():
        parts.append(tail)
    return parts


def _parse_flow_list(text: str, lineno: int) -> list:
    inner = text[1:-1].strip()
    if inner == "":
        return []
    return [_parse_scalar(part, lineno) for part in _split_flow(inner, lineno)]


def _parse_flow_map(text: str, lineno: int) -> dict:
    inner = text[1:-1].strip()
    result: dict = {}
    if inner == "":
        return result
    for part in _split_flow(inner, lineno):
        key, sep, value = _split_key(part.strip())
        if not sep:
            raise YamlError(f"line {lineno}: bad flow map entry: {part!r}")
        if key in result:
            raise YamlError(f"line {lineno}: duplicate key {key!r}")
        result[key] = _parse_scalar(value, lineno)
    return result
