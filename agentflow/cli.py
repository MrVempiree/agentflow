"""Command-line interface: ``agentflow run|validate|list-providers``."""

from __future__ import annotations

import argparse
import sys

from .providers import PROVIDERS, ProviderError, get_provider
from .runner import Runner
from .workflow import WorkflowError, load_workflow, validate_workflow
from .yamlmini import parse as parse_yaml

__version__ = "0.1.0"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentflow",
        description="Run multi-step AI workflows defined in YAML.",
    )
    parser.add_argument("--version", action="version", version=f"agentflow {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run a workflow file.")
    run.add_argument("workflow", help="Path to the workflow YAML file.")
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would run without running anything.",
    )
    run.add_argument(
        "--quiet",
        action="store_true",
        help="Only print step results, not the banner.",
    )

    validate = sub.add_parser("validate", help="Validate a workflow file without running it.")
    validate.add_argument("workflow", help="Path to the workflow YAML file.")

    sub.add_parser("list-providers", help="List the available LLM providers.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "list-providers":
        print("Available LLM providers:")
        for name in PROVIDERS:
            note = {
                "mock": "deterministic offline provider (no key, no network)",
                "openai": "OpenAI-compatible chat API (key from OPENAI_API_KEY by default)",
                "gemini": "Google Gemini API (key from GEMINI_API_KEY by default)",
            }[name]
            print(f"  {name:<8} {note}")
        return 0

    if args.command == "validate":
        try:
            workflow = load_workflow(args.workflow)
        except WorkflowError as exc:
            print(f"invalid: {exc}", file=sys.stderr)
            return 1
        print(f"valid: {args.workflow}")
        print(f"  name:     {workflow.name}")
        print(f"  provider: {workflow.provider.get('name', 'mock')}")
        print(f"  steps:    {len(workflow.steps)} ({', '.join(s.type for s in workflow.steps)})")
        return 0

    # run
    try:
        workflow = load_workflow(args.workflow)
    except WorkflowError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        provider = get_provider(workflow.provider)
    except ProviderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if not args.quiet:
        mode = " (dry run -- nothing will execute)" if args.dry_run else ""
        print(f"agentflow {__version__} — running workflow {workflow.name!r}{mode}")
        print(f"provider: {provider.name}")

    runner = Runner(workflow, provider, dry_run=args.dry_run)
    result = runner.run()
    for step in result.steps:
        mark = {"ok": "✓", "skipped": "↷", "failed": "✗", "dry-run": "·"}[step.status]
        line = f"[{mark}] {step.id} ({step.type}): {step.status}"
        if step.detail:
            line += f" — {step.detail}"
        print(line)
        if step.status == "ok" and isinstance(step.output, dict):
            output = step.output.get("output")
            if isinstance(output, str) and output:
                preview = output if len(output) <= 300 else output[:300] + "..."
                print(f"      {preview}")
    if not result.ok:
        failed = result.failed[0]
        print(f"error: workflow failed at step {failed.id!r}: {failed.detail}",
              file=sys.stderr)
        return 1
    print(f"done: workflow {workflow.name!r} completed ({len(result.steps)} steps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
