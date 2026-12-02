"""The workflow runner: executes validated workflows step by step.

Safety model (this is the core of the project, not a footnote):

* ``run_command`` runs only commands whose first word is listed in the
  workflow file's ``allow_commands``. No shell (``shell=False``), ever.
* ``write_file`` may only write relative paths *inside* the current working
  directory -- ``..`` escapes and absolute paths are rejected.
* every step has a timeout (default 30s, max 300s); a step that hangs is
  killed and reported as failed.
* ``--dry-run`` prints what *would* happen and touches nothing: no network,
  no files, no commands, no LLM calls.
* a step's ``when:`` expression is evaluated by the safe mini-language in
  :mod:`agentflow.conditions` -- no ``eval()``, no code execution.

Each step's output is stored under ``steps.<id>`` in the run context, so
later steps can reference it with ``{{steps.<id>.output}}`` (or
``.body`` / ``.status`` for ``fetch_url``).
"""

from __future__ import annotations

import os
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .conditions import ConditionError, evaluate as evaluate_condition
from .providers import BaseProvider
from .templates import TemplateError, render, render_value
from .workflow import Step, Workflow


class StepError(RuntimeError):
    """Raised when a step fails during execution."""


class SafetyError(RuntimeError):
    """Raised when a step violates the safety model (allowlist, paths)."""


@dataclass
class StepResult:
    id: str
    type: str
    status: str  # "ok" | "skipped" | "failed" | "dry-run"
    output: object = None
    detail: str = ""


@dataclass
class RunResult:
    workflow_name: str
    steps: list[StepResult] = field(default_factory=list)
    context: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(step.status in ("ok", "skipped", "dry-run") for step in self.steps)

    @property
    def failed(self) -> list[StepResult]:
        return [step for step in self.steps if step.status == "failed"]


class Runner:
    def __init__(
        self,
        workflow: Workflow,
        provider: BaseProvider,
        dry_run: bool = False,
        workdir: str | None = None,
    ) -> None:
        self.workflow = workflow
        self.provider = provider
        self.dry_run = dry_run
        self.workdir = os.path.abspath(workdir or os.getcwd())
        self.context: dict = {"vars": dict(workflow.vars), "steps": {}}

    # -- main loop ----------------------------------------------------------
    def run(self) -> RunResult:
        result = RunResult(workflow_name=self.workflow.name)
        for step in self.workflow.steps:
            step_result = self._run_step(step)
            result.steps.append(step_result)
            self.context["steps"][step.id] = _context_value(step_result)
            if step_result.status == "failed":
                break
        result.context = self.context
        return result

    def _run_step(self, step: Step) -> StepResult:
        if self.dry_run:
            # Dry-run prints what would run; earlier steps never executed,
            # so their outputs do not exist and `when:` cannot be evaluated.
            return StepResult(
                step.id, step.type, "dry-run",
                detail=self._describe(step),
            )
        if step.when is not None:
            try:
                if not evaluate_condition(step.when, self.context):
                    return StepResult(step.id, step.type, "skipped",
                                      detail=f"when: {step.when!r} was false")
            except ConditionError as exc:
                return StepResult(step.id, step.type, "failed", detail=str(exc))

        try:
            output = self._execute(step)
        except (StepError, SafetyError, TemplateError) as exc:
            return StepResult(step.id, step.type, "failed", detail=str(exc))
        return StepResult(step.id, step.type, "ok", output=output)

    # -- step implementations ----------------------------------------------
    def _execute(self, step: Step) -> object:
        handler = {
            "fetch_url": self._fetch_url,
            "llm": self._llm,
            "write_file": self._write_file,
            "read_file": self._read_file,
            "run_command": self._run_command,
            "summarize": self._summarize,
            "condition": self._condition,
        }[step.type]
        return handler(step)

    def _fetch_url(self, step: Step) -> dict:
        url = render(str(step.config["url"]), self.context)
        headers = render_value(step.config.get("headers", {}), self.context)
        request = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=step.timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return {
                    "status": resp.status,
                    "body": body,
                    "url": url,
                    "output": body,
                }
        except urllib.error.HTTPError as exc:
            return {
                "status": exc.code,
                "body": exc.read().decode("utf-8", errors="replace"),
                "url": url,
                "output": f"HTTP {exc.code}",
            }
        except urllib.error.URLError as exc:
            raise StepError(f"fetch_url failed for {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise StepError(f"fetch_url timed out after {step.timeout}s: {url}") from exc

    def _llm(self, step: Step) -> dict:
        prompt = render(str(step.config["prompt"]), self.context)
        try:
            text = self.provider.complete(prompt, model=step.config.get("model"))
        except Exception as exc:
            raise StepError(f"llm step failed: {exc}") from exc
        return {"output": text, "prompt": prompt}

    def _read_file(self, step: Step) -> dict:
        raw_path = render(str(step.config["path"]), self.context)
        target = self._safe_path(raw_path)
        try:
            with open(target, encoding="utf-8") as handle:
                content = handle.read()
        except OSError as exc:
            raise StepError(f"read_file failed for {raw_path}: {exc}") from exc
        return {"output": content, "path": target, "bytes": len(content.encode())}

    def _write_file(self, step: Step) -> dict:
        raw_path = render(str(step.config["path"]), self.context)
        content = render(str(step.config["content"]), self.context)
        target = self._safe_path(raw_path)
        os.makedirs(os.path.dirname(target) or self.workdir, exist_ok=True)
        try:
            with open(target, "w", encoding="utf-8") as handle:
                handle.write(content)
        except OSError as exc:
            raise StepError(f"write_file failed for {raw_path}: {exc}") from exc
        return {"output": target, "path": target, "bytes": len(content.encode())}

    def _run_command(self, step: Step) -> dict:
        raw = step.config["command"]
        if isinstance(raw, str):
            import shlex

            argv = shlex.split(render(raw, self.context))
        else:
            argv = [render(str(part), self.context) for part in raw]
        if not argv:
            raise StepError("run_command received an empty command")
        program = argv[0]
        if program not in self.workflow.allow_commands:
            raise SafetyError(
                f"command {program!r} is not in allow_commands "
                f"{self.workflow.allow_commands}; add it to the workflow file "
                "explicitly if you trust it"
            )
        try:
            proc = subprocess.run(
                argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=step.timeout,
                cwd=self.workdir,
            )
        except subprocess.TimeoutExpired as exc:
            raise StepError(
                f"command timed out after {step.timeout}s: {' '.join(argv)}"
            ) from exc
        except FileNotFoundError as exc:
            raise StepError(f"command not found: {program!r}") from exc
        if proc.returncode != 0:
            raise StepError(
                f"command exited with code {proc.returncode}: "
                f"{' '.join(argv)}\nstderr: {proc.stderr.strip()}"
            )
        return {"output": proc.stdout, "stdout": proc.stdout,
                "stderr": proc.stderr, "returncode": proc.returncode}

    def _summarize(self, step: Step) -> dict:
        text = render(str(step.config["input"]), self.context)
        max_lines = int(step.config.get("max_lines", 5))
        prompt = (
            f"Summarise the following text in at most {max_lines} short bullet "
            f"points. Keep only the key facts.\n\n{text}"
        )
        try:
            summary = self.provider.complete(prompt, model=step.config.get("model"))
        except Exception as exc:
            raise StepError(f"summarize step failed: {exc}") from exc
        return {"output": summary}

    def _condition(self, step: Step) -> dict:
        expression = render(str(step.config["expression"]), self.context)
        try:
            value = evaluate_condition(expression, self.context)
        except ConditionError as exc:
            raise StepError(str(exc)) from exc
        return {"output": value, "result": value, "expression": expression}

    # -- safety helpers ------------------------------------------------------
    def _safe_path(self, raw_path: str) -> str:
        if os.path.isabs(raw_path):
            raise SafetyError(
                f"write_file path must be relative, got absolute path {raw_path!r}"
            )
        # realpath() resolves symlinks: abspath()+commonpath() alone let a
        # planted symlink inside the workdir point at a file outside it
        # (e.g. link -> /etc) and the write/read would follow it out of
        # the sandbox. Resolve both sides before comparing.
        workdir = os.path.realpath(self.workdir)
        target = os.path.realpath(os.path.join(workdir, raw_path))
        if os.path.commonpath([target, workdir]) != workdir:
            raise SafetyError(
                f"write_file path {raw_path!r} escapes the working directory"
            )
        return target

    def _describe(self, step: Step) -> str:
        descriptions = {
            "fetch_url": lambda: f"GET {render(str(step.config['url']), self.context)}",
            "llm": lambda: "call LLM provider "
            f"{self.provider.name!r} with rendered prompt",
            "write_file": lambda: f"write {render(str(step.config['path']), self.context)}",
            "read_file": lambda: f"read {render(str(step.config['path']), self.context)}",
            "run_command": lambda: f"run {' '.join(map(str, step.config['command'])) if isinstance(step.config['command'], list) else step.config['command']}",
            "summarize": lambda: "summarise input with the LLM provider",
            "condition": lambda: f"evaluate {step.config['expression']!r}",
        }
        try:
            return descriptions[step.type]()
        except (TemplateError, KeyError):
            return f"{step.type} step (template not resolved in dry-run)"


def _context_value(result: StepResult) -> object:
    """The value later steps see as ``steps.<id>``."""
    if isinstance(result.output, dict):
        return result.output
    return {"output": result.output, "status": result.status}
