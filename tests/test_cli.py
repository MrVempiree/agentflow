"""Tests for the CLI and the bundled example workflows."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from agentflow.cli import main
from agentflow.providers import MockProvider
from agentflow.runner import Runner
from agentflow.workflow import load_workflow

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run_cli(argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class TestCli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name
        self.wf_path = os.path.join(self.tmp, "wf.yaml")
        with open(self.wf_path, "w", encoding="utf-8") as handle:
            handle.write(
                "name: cli-demo\n"
                "provider:\n"
                "  name: mock\n"
                "steps:\n"
                "  - id: ask\n"
                "    type: llm\n"
                "    prompt: hello\n"
            )

    def tearDown(self):
        self._td.cleanup()

    def test_list_providers(self):
        code, out, _ = run_cli(["list-providers"])
        self.assertEqual(code, 0)
        for name in ("mock", "openai", "gemini"):
            self.assertIn(name, out)

    def test_validate_valid(self):
        code, out, _ = run_cli(["validate", self.wf_path])
        self.assertEqual(code, 0)
        self.assertIn("valid:", out)
        self.assertIn("cli-demo", out)

    def test_validate_invalid(self):
        bad = os.path.join(self.tmp, "bad.yaml")
        with open(bad, "w", encoding="utf-8") as handle:
            handle.write("name: bad\nsteps: []\n")
        code, _, err = run_cli(["validate", bad])
        self.assertEqual(code, 1)
        self.assertIn("invalid", err)

    def test_run_success(self):
        code, out, _ = run_cli(["run", "--quiet", self.wf_path])
        self.assertEqual(code, 0)
        self.assertIn("[✓] ask (llm): ok", out)
        self.assertIn("done:", out)

    def test_run_dry_run(self):
        code, out, _ = run_cli(["run", "--dry-run", "--quiet", self.wf_path])
        self.assertEqual(code, 0)
        self.assertIn("dry-run", out)

    def test_run_missing_file(self):
        code, _, err = run_cli(["run", os.path.join(self.tmp, "nope.yaml")])
        self.assertEqual(code, 1)
        self.assertIn("error", err)

    def test_run_failing_workflow_returns_1(self):
        bad = os.path.join(self.tmp, "fail.yaml")
        with open(bad, "w", encoding="utf-8") as handle:
            handle.write(
                "name: fail\n"
                "steps:\n"
                "  - id: r\n"
                "    type: read_file\n"
                "    path: missing.txt\n"
            )
        code, _, err = run_cli(["run", "--quiet", bad])
        self.assertEqual(code, 1)
        self.assertIn("failed", err)


class TestExamples(unittest.TestCase):
    def test_examples_validate(self):
        for name in ("daily-security-digest.yaml", "readme-summarizer.yaml"):
            path = os.path.join(REPO_ROOT, "examples", name)
            wf = load_workflow(path)
            self.assertEqual(wf.provider["name"], "mock")

    def test_examples_run_offline(self):
        for name in ("daily-security-digest.yaml", "readme-summarizer.yaml"):
            with tempfile.TemporaryDirectory() as tmp:
                # Copy examples + README into a scratch dir so writes land there.
                import shutil

                shutil.copytree(os.path.join(REPO_ROOT, "examples"),
                                os.path.join(tmp, "examples"))
                shutil.copy(os.path.join(REPO_ROOT, "README.md"),
                            os.path.join(tmp, "README.md"))
                wf = load_workflow(os.path.join(tmp, "examples", name))
                result = Runner(wf, MockProvider(), workdir=tmp).run()
                self.assertTrue(result.ok, f"{name} failed: {result.steps}")


if __name__ == "__main__":
    unittest.main()
