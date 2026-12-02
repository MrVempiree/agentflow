"""Workflow definition: parsing and validation.

A workflow file is YAML (see :mod:`agentflow.yamlmini`) with this shape::

    name: daily-security-digest
    description: Fetch security news and summarise it.
    provider:
      name: mock
    vars:
      topic: cybersecurity
    allow_commands: [echo]
    steps:
      - id: fetch
        type: fetch_url
        url: https://example.com/news
        timeout: 15
      - id: digest
        type: llm
        prompt: |
          Summarise this: {{steps.fetch.body}}
      - id: save
        type: write_file
        path: digest.md
        content: "{{steps.digest.output}}"

Validation happens *before* anything runs, so a typo fails fast instead of
halfway through a workflow that already wrote files.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .yamlmini import YamlError, parse as parse_yaml

STEP_TYPES = ("fetch_url", "llm", "write_file", "read_file", "run_command", "summarize", "condition")

# The only keys allowed at the top level of a workflow file. Anything
# else is rejected: a typo'd key (e.g. "stepps:" or "alllow_commands:")
# used to be silently ignored, so the workflow ran without the setting
# the author thought they had set.
TOP_LEVEL_KEYS = frozenset(
    {"name", "description", "provider", "vars", "allow_commands", "steps"}
)

# Fields each step type requires / allows (besides id, type, timeout, when).
_STEP_FIELDS: dict[str, tuple[set[str], set[str]]] = {
    "fetch_url": ({"url"}, {"method", "headers"}),
    "llm": ({"prompt"}, {"model"}),
    "write_file": ({"path", "content"}, set()),
    "read_file": ({"path"}, set()),
    "run_command": ({"command"}, set()),
    "summarize": ({"input"}, {"max_lines", "model"}),
    "condition": ({"expression"}, set()),
}

DEFAULT_TIMEOUT = 30
MAX_TIMEOUT = 300


class WorkflowError(ValueError):
    """Raised when a workflow file is invalid."""


@dataclass
class Step:
    id: str
    type: str
    config: dict = field(default_factory=dict)
    timeout: int = DEFAULT_TIMEOUT
    when: str | None = None


@dataclass
class Workflow:
    name: str
    description: str = ""
    provider: dict = field(default_factory=lambda: {"name": "mock"})
    vars: dict = field(default_factory=dict)
    allow_commands: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)


def load_workflow(path: str) -> Workflow:
    """Read and validate the workflow file at *path*."""
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise WorkflowError(f"cannot read workflow file {path}: {exc}") from exc
    try:
        data = parse_yaml(text)
    except YamlError as exc:
        raise WorkflowError(f"invalid YAML in {path}: {exc}") from exc
    return validate_workflow(data, source=path)


def validate_workflow(data: object, source: str = "<workflow>") -> Workflow:
    """Validate a parsed workflow mapping; returns a :class:`Workflow`."""
    if not isinstance(data, dict):
        raise WorkflowError(f"{source}: workflow must be a mapping at the top level")
    unknown = sorted(set(data) - TOP_LEVEL_KEYS)
    if unknown:
        raise WorkflowError(
            f"{source}: unknown top-level key(s): {', '.join(unknown)}; "
            f"allowed keys: {', '.join(sorted(TOP_LEVEL_KEYS))}"
        )
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise WorkflowError(f"{source}: 'name' is required and must be a non-empty string")

    provider = data.get("provider", {"name": "mock"})
    if provider is None:
        provider = {"name": "mock"}
    if not isinstance(provider, dict):
        raise WorkflowError(f"{source}: 'provider' must be a mapping")
    provider_name = str(provider.get("name", "mock")).lower()
    if provider_name not in ("mock", "openai", "gemini"):
        raise WorkflowError(
            f"{source}: unknown provider {provider_name!r}; "
            "available providers: mock, openai, gemini"
        )
    if "api_key" in provider or "key" in provider:
        raise WorkflowError(
            f"{source}: never put an API key in a workflow file; "
            "use 'api_key_env' to name the environment variable instead"
        )

    vars_block = data.get("vars", {})
    if vars_block is None:
        vars_block = {}
    if not isinstance(vars_block, dict):
        raise WorkflowError(f"{source}: 'vars' must be a mapping")

    allow_commands = data.get("allow_commands", [])
    if allow_commands is None:
        allow_commands = []
    if not isinstance(allow_commands, list) or not all(
        isinstance(item, str) for item in allow_commands
    ):
        raise WorkflowError(f"{source}: 'allow_commands' must be a list of strings")

    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise WorkflowError(f"{source}: 'steps' must be a non-empty list")

    steps: list[Step] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_steps):
        steps.append(_validate_step(raw, index, source, seen_ids))

    description = data.get("description", "")
    if not isinstance(description, str):
        raise WorkflowError(f"{source}: 'description' must be a string")

    return Workflow(
        name=name.strip(),
        description=description,
        provider=provider,
        vars=vars_block,
        allow_commands=list(allow_commands),
        steps=steps,
    )


def _validate_step(raw: object, index: int, source: str, seen_ids: set[str]) -> Step:
    where = f"{source}: step {index + 1}"
    if not isinstance(raw, dict):
        raise WorkflowError(f"{where}: each step must be a mapping")
    step_id = raw.get("id")
    if not isinstance(step_id, str) or not step_id.strip():
        raise WorkflowError(f"{where}: 'id' is required and must be a non-empty string")
    step_id = step_id.strip()
    if step_id in seen_ids:
        raise WorkflowError(f"{where}: duplicate step id {step_id!r}")
    seen_ids.add(step_id)

    step_type = raw.get("type")
    if step_type not in STEP_TYPES:
        raise WorkflowError(
            f"{where}: unknown step type {step_type!r}; "
            f"available types: {', '.join(STEP_TYPES)}"
        )

    required, optional = _STEP_FIELDS[step_type]
    config: dict = {}
    for key, value in raw.items():
        if key in ("id", "type", "timeout", "when"):
            continue
        if key not in required and key not in optional:
            raise WorkflowError(
                f"{where}: unknown field {key!r} for step type {step_type!r}"
            )
        config[key] = value
    missing = [key for key in required if key not in config]
    if missing:
        raise WorkflowError(
            f"{where}: step type {step_type!r} requires field(s): {', '.join(missing)}"
        )
    if step_type == "run_command" and not isinstance(config["command"], (str, list)):
        raise WorkflowError(f"{where}: 'command' must be a string or a list of strings")
    if step_type == "run_command" and isinstance(config["command"], list) and not all(
        isinstance(item, str) for item in config["command"]
    ):
        raise WorkflowError(f"{where}: 'command' list items must be strings")
    if step_type == "fetch_url":
        method = str(config.get("method", "GET")).upper()
        if method != "GET":
            raise WorkflowError(f"{where}: fetch_url only supports GET (got {method!r})")
        config["method"] = method
        if "headers" in config and not isinstance(config["headers"], dict):
            raise WorkflowError(f"{where}: 'headers' must be a mapping")

    timeout = raw.get("timeout", DEFAULT_TIMEOUT)
    if not isinstance(timeout, int) or isinstance(timeout, bool):
        raise WorkflowError(f"{where}: 'timeout' must be an integer number of seconds")
    if timeout <= 0 or timeout > MAX_TIMEOUT:
        raise WorkflowError(
            f"{where}: 'timeout' must be between 1 and {MAX_TIMEOUT} seconds"
        )

    when = raw.get("when")
    if when is not None and not isinstance(when, str):
        raise WorkflowError(f"{where}: 'when' must be a string expression")

    return Step(id=step_id, type=step_type, config=config, timeout=timeout, when=when)
