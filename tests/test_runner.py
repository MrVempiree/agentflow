"""Tests for the runner: end-to-end runs, safety blocks, dry-run."""

import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from agentflow.providers import MockProvider
from agentflow.runner import Runner, SafetyError, StepError
from agentflow.workflow import Workflow, validate_workflow


def make_workflow(steps, **overrides):
    data = {"name": "test", "provider": {"name": "mock"}, "steps": steps}
    data.update(overrides)
    return validate_workflow(data)


class LocalServer:
    """Tiny deterministic HTTP server for fetch_url tests."""

    def __init__(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/ok":
                    body = b"hello world CVE-2026-1"
                    self.send_response(200)
                elif self.path == "/missing":
                    body = b"not here"
                    self.send_response(404)
                else:
                    body = b"nope"
                    self.send_response(500)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class TestRunnerEndToEnd(unittest.TestCase):
    def run_workflow(self, workflow, dry_run=False, workdir=None):
        runner = Runner(workflow, MockProvider(), dry_run=dry_run,
                        workdir=workdir or self.tmp)
        return runner.run()

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def test_mock_end_to_end(self):
        wf = make_workflow([
            {"id": "ask", "type": "llm", "prompt": "Summarise: security is important"},
            {"id": "save", "type": "write_file", "path": "out.txt",
             "content": "{{steps.ask.output}}"},
        ])
        result = self.run_workflow(wf)
        self.assertTrue(result.ok)
        self.assertEqual([s.status for s in result.steps], ["ok", "ok"])
        with open(os.path.join(self.tmp, "out.txt"), encoding="utf-8") as handle:
            self.assertIn("Summarise: security is important", handle.read())

    def test_fetch_url_local_server(self):
        with LocalServer() as server:
            wf = make_workflow([
                {"id": "fetch", "type": "fetch_url",
                 "url": f"http://127.0.0.1:{server.port}/ok"},
                {"id": "digest", "type": "summarize",
                 "input": "{{steps.fetch.body}}", "max_lines": 2},
            ])
            result = self.run_workflow(wf)
            self.assertTrue(result.ok)
            self.assertEqual(result.context["steps"]["fetch"]["status"], 200)
            self.assertIn("hello world", result.context["steps"]["fetch"]["body"])

    def test_fetch_url_404_is_not_a_crash(self):
        with LocalServer() as server:
            wf = make_workflow([
                {"id": "fetch", "type": "fetch_url",
                 "url": f"http://127.0.0.1:{server.port}/missing"},
                {"id": "check", "type": "condition",
                 "expression": "steps.fetch.status == 404"},
            ])
            result = self.run_workflow(wf)
            self.assertTrue(result.ok)
            self.assertEqual(result.context["steps"]["check"]["result"], True)

    def test_condition_skips_step(self):
        wf = make_workflow([
            {"id": "gate", "type": "condition", "expression": "1 == 2"},
            {"id": "save", "type": "write_file", "path": "skipped.txt",
             "content": "nope", "when": "steps.gate.result == true"},
        ])
        result = self.run_workflow(wf)
        self.assertTrue(result.ok)
        self.assertEqual(result.steps[1].status, "skipped")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "skipped.txt")))

    def test_condition_step_result(self):
        wf = make_workflow([
            {"id": "gate", "type": "condition", "expression": "'CVE' == 'CVE'"},
        ])
        result = self.run_workflow(wf)
        self.assertTrue(result.ok)
        self.assertTrue(result.context["steps"]["gate"]["result"])

    def test_when_false_skips_and_later_steps_still_run(self):
        wf = make_workflow([
            {"id": "a", "type": "llm", "prompt": "first"},
            {"id": "b", "type": "llm", "prompt": "second",
             "when": "steps.a.output contains 'zzz'"},
            {"id": "c", "type": "llm", "prompt": "third"},
        ])
        result = self.run_workflow(wf)
        self.assertEqual([s.status for s in result.steps], ["ok", "skipped", "ok"])

    def test_summarize_uses_provider(self):
        wf = make_workflow([
            {"id": "s", "type": "summarize", "input": "alpha beta gamma", "max_lines": 3},
        ])
        result = self.run_workflow(wf)
        self.assertTrue(result.ok)
        self.assertIn("alpha beta gamma", result.context["steps"]["s"]["output"])

    def test_read_file(self):
        with open(os.path.join(self.tmp, "in.txt"), "w", encoding="utf-8") as handle:
            handle.write("readme content")
        wf = make_workflow([
            {"id": "r", "type": "read_file", "path": "in.txt"},
        ])
        result = self.run_workflow(wf)
        self.assertTrue(result.ok)
        self.assertEqual(result.context["steps"]["r"]["output"], "readme content")

    def test_failure_stops_workflow(self):
        wf = make_workflow([
            {"id": "bad", "type": "read_file", "path": "does-not-exist.txt"},
            {"id": "later", "type": "llm", "prompt": "should not run"},
        ])
        result = self.run_workflow(wf)
        self.assertFalse(result.ok)
        self.assertEqual(len(result.steps), 1)
        self.assertEqual(result.steps[0].status, "failed")

    def test_unknown_template_variable_fails_step(self):
        wf = make_workflow([
            {"id": "a", "type": "llm", "prompt": "{{vars.missing}}"},
        ])
        result = self.run_workflow(wf)
        self.assertFalse(result.ok)
        self.assertIn("unknown variable", result.steps[0].detail)


class TestSafety(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def _run(self, workflow):
        return Runner(workflow, MockProvider(), workdir=self.tmp).run()

    def test_disallowed_command_rejected(self):
        wf = make_workflow([
            {"id": "c", "type": "run_command", "command": ["rm", "-rf", "/"]},
        ], allow_commands=["echo"])
        result = self._run(wf)
        self.assertFalse(result.ok)
        self.assertEqual(result.steps[0].status, "failed")
        self.assertIn("not in allow_commands", result.steps[0].detail)

    def test_allowed_command_runs(self):
        wf = make_workflow([
            {"id": "c", "type": "run_command", "command": ["echo", "hello"]},
        ], allow_commands=["echo"])
        result = self._run(wf)
        self.assertTrue(result.ok)
        self.assertIn("hello", result.context["steps"]["c"]["stdout"])

    def test_command_string_form_split_safely(self):
        wf = make_workflow([
            {"id": "c", "type": "run_command", "command": "echo a; rm -rf /"},
        ], allow_commands=["echo"])
        result = self._run(wf)
        # shlex splits on ';' as a separate token -- the shell never runs,
        # so ';' is just an argument to echo, not a command separator.
        self.assertTrue(result.ok)
        self.assertIn("a; rm -rf /", result.context["steps"]["c"]["stdout"])

    def test_write_file_path_escape_rejected(self):
        wf = make_workflow([
            {"id": "w", "type": "write_file", "path": "../escape.txt", "content": "x"},
        ])
        result = self._run(wf)
        self.assertFalse(result.ok)
        self.assertIn("escapes the working directory", result.steps[0].detail)

    def test_write_file_absolute_path_rejected(self):
        wf = make_workflow([
            {"id": "w", "type": "write_file", "path": "/tmp/escape.txt", "content": "x"},
        ])
        result = self._run(wf)
        self.assertFalse(result.ok)
        self.assertIn("must be relative", result.steps[0].detail)

    def test_read_file_path_escape_rejected(self):
        wf = make_workflow([
            {"id": "r", "type": "read_file", "path": "../../etc/passwd"},
        ])
        result = self._run(wf)
        self.assertFalse(result.ok)

    def test_symlink_inside_workdir_pointing_out_is_rejected(self):
        """A planted symlink must not escape the sandbox: the old
        abspath()+commonpath() check saw 'link' as inside the workdir and
        followed it out to the target file."""
        outside = os.path.join(os.path.dirname(self.tmp), "outside.txt")
        with open(outside, "w", encoding="utf-8") as handle:
            handle.write("secret")
        try:
            os.symlink(outside, os.path.join(self.tmp, "link.txt"))
            wf = make_workflow([
                {"id": "r", "type": "read_file", "path": "link.txt"},
            ])
            result = self._run(wf)
            self.assertFalse(result.ok)
            self.assertIn("escapes the working directory",
                          result.steps[0].detail)

            wf = make_workflow([
                {"id": "w", "type": "write_file", "path": "link.txt",
                 "content": "pwned"},
            ])
            result = self._run(wf)
            self.assertFalse(result.ok)
            self.assertIn("escapes the working directory",
                          result.steps[0].detail)
            with open(outside, encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "secret")
        finally:
            os.unlink(outside)

    def test_symlink_to_inside_file_is_allowed(self):
        """A symlink that stays inside the workdir is harmless and still
        works."""
        target = os.path.join(self.tmp, "real.txt")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("hello")
        os.symlink(target, os.path.join(self.tmp, "alias.txt"))
        wf = make_workflow([
            {"id": "r", "type": "read_file", "path": "alias.txt"},
        ])
        result = self._run(wf)
        self.assertTrue(result.ok)
        self.assertIn("hello", result.context["steps"]["r"]["output"])

    def test_failing_command_fails_step(self):
        wf = make_workflow([
            {"id": "c", "type": "run_command", "command": ["false"]},
        ], allow_commands=["false"])
        result = self._run(wf)
        self.assertFalse(result.ok)
        self.assertIn("exited with code 1", result.steps[0].detail)

    def test_missing_command_fails_step(self):
        wf = make_workflow([
            {"id": "c", "type": "run_command", "command": ["no-such-binary-xyz"]},
        ], allow_commands=["no-such-binary-xyz"])
        result = self._run(wf)
        self.assertFalse(result.ok)


class TestDryRun(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def test_dry_run_touches_nothing(self):
        wf = make_workflow([
            {"id": "w", "type": "write_file", "path": "out.txt", "content": "x"},
            {"id": "c", "type": "run_command", "command": ["echo", "hi"]},
            {"id": "l", "type": "llm", "prompt": "hi"},
        ], allow_commands=["echo"])
        result = Runner(wf, MockProvider(), dry_run=True, workdir=self.tmp).run()
        self.assertTrue(result.ok)
        self.assertTrue(all(s.status == "dry-run" for s in result.steps))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "out.txt")))

    def test_dry_run_describes_steps(self):
        wf = make_workflow([
            {"id": "f", "type": "fetch_url", "url": "https://example.com"},
        ])
        result = Runner(wf, MockProvider(), dry_run=True, workdir=self.tmp).run()
        self.assertIn("https://example.com", result.steps[0].detail)


if __name__ == "__main__":
    unittest.main()
