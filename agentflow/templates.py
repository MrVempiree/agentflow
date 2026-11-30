"""``{{variable}}`` template rendering for prompts, URLs and file contents.

Variables resolve against the run context (a nested dict of step outputs
plus top-level ``vars`` from the workflow file). Dotted paths such as
``{{steps.fetch.body}}`` walk nested dicts; ``{{steps.fetch.status}}``
renders numbers as-is. A missing variable is an error -- workflows should
never silently render an empty prompt.
"""

from __future__ import annotations

import re

_TEMPLATE_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")


class TemplateError(ValueError):
    """Raised when a template references an unknown variable."""


def lookup(context: dict, path: str) -> object:
    """Resolve a dotted path (``steps.fetch.body``) inside *context*."""
    current: object = context
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise TemplateError(f"unknown variable: {{{{{path}}}}}")
    return current


def render(template: str, context: dict) -> str:
    """Render every ``{{var}}`` in *template* against *context*."""
    def _replace(match: re.Match[str]) -> str:
        value = lookup(context, match.group(1))
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is None:
            return ""
        return str(value)

    return _TEMPLATE_RE.sub(_replace, template)


def render_value(value: object, context: dict) -> object:
    """Recursively render templates inside strings, lists and dicts."""
    if isinstance(value, str):
        return render(value, context)
    if isinstance(value, list):
        return [render_value(item, context) for item in value]
    if isinstance(value, dict):
        return {key: render_value(item, context) for key, item in value.items()}
    return value
