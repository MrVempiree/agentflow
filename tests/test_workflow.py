"""Tests for workflow parsing and validation."""

import unittest

from agentflow.workflow import WorkflowError, validate_workflow

VALID = {
    "name": "demo",
    "provider": {"name": "mock"},
    "vars": {"topic": "security"},
    "allow_commands": ["echo"],
    "steps": [
        {"id": "fetch", "type": "fetch_url", "url": "https://example.com"},
        {"id": "digest", "type": "llm", "prompt": "Summarise {{steps.fetch.body}}"},
        {"id": "save", "type": "write_file", "path": "out.md",
         "content": "{{steps.digest.output}}"},
    ],
}


def with_steps(steps, **overrides):
    data = dict(VALID)
    data["steps"] = steps
    data.update(overrides)
    return data


class TestValidation(unittest.TestCase):
    def test_valid_workflow(self):
        wf = validate_workflow(VALID)
        self.assertEqual(wf.name, "demo")
        self.assertEqual(len(wf.steps), 3)
        self.assertEqual(wf.vars["topic"], "security")
        self.assertEqual(wf.allow_commands, ["echo"])

    def test_defaults(self):
        wf = validate_workflow({"name": "x", "steps": [{"id": "a", "type": "condition",
                                                        "expression": "true"}]})
        self.assertEqual(wf.provider, {"name": "mock"})
        self.assertEqual(wf.steps[0].timeout, 30)

    def test_missing_name(self):
        with self.assertRaises(WorkflowError):
            validate_workflow({"steps": [{"id": "a", "type": "condition", "expression": "true"}]})

    def test_empty_name(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps(VALID["steps"], name="  "))

    def test_not_a_mapping(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(["not", "a", "mapping"])

    def test_empty_steps(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([]))

    def test_unknown_step_type(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([{"id": "a", "type": "teleport"}]))

    def test_unknown_top_level_key_rejected(self):
        # A typo'd top-level key used to be silently ignored, so the
        # workflow ran without the setting the author thought they set.
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps(
                VALID["steps"], stepps=[], allow_command=["echo"]))
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps(VALID["steps"], timeout=60))

    def test_duplicate_step_id(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([
                {"id": "a", "type": "condition", "expression": "true"},
                {"id": "a", "type": "condition", "expression": "true"},
            ]))

    def test_missing_step_id(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([{"type": "condition", "expression": "true"}]))

    def test_missing_required_field(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([{"id": "a", "type": "llm"}]))

    def test_unknown_field_rejected(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([
                {"id": "a", "type": "llm", "prompt": "hi", "surprise": 1},
            ]))

    def test_unknown_provider(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps(VALID["steps"], provider={"name": "skynet"}))

    def test_api_key_in_workflow_rejected(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps(
                VALID["steps"], provider={"name": "openai", "api_key": "sk-secret"}))

    def test_fetch_url_only_get(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([
                {"id": "a", "type": "fetch_url", "url": "https://example.com", "method": "POST"},
            ]))

    def test_timeout_bounds(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([
                {"id": "a", "type": "condition", "expression": "true", "timeout": 0},
            ]))
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps([
                {"id": "a", "type": "condition", "expression": "true", "timeout": 999},
            ]))
        wf = validate_workflow(with_steps([
            {"id": "a", "type": "condition", "expression": "true", "timeout": 300},
        ]))
        self.assertEqual(wf.steps[0].timeout, 300)

    def test_allow_commands_must_be_strings(self):
        with self.assertRaises(WorkflowError):
            validate_workflow(with_steps(VALID["steps"], allow_commands=["echo", 42]))

    def test_all_step_types_validate(self):
        wf = validate_workflow(with_steps([
            {"id": "f", "type": "fetch_url", "url": "https://example.com"},
            {"id": "l", "type": "llm", "prompt": "hi"},
            {"id": "w", "type": "write_file", "path": "a.txt", "content": "x"},
            {"id": "r", "type": "read_file", "path": "a.txt"},
            {"id": "c", "type": "run_command", "command": ["echo", "hi"]},
            {"id": "s", "type": "summarize", "input": "some text"},
            {"id": "k", "type": "condition", "expression": "true"},
        ], allow_commands=["echo"]))
        self.assertEqual([s.type for s in wf.steps],
                         ["fetch_url", "llm", "write_file", "read_file",
                          "run_command", "summarize", "condition"])

    def test_run_command_string_form(self):
        wf = validate_workflow(with_steps([
            {"id": "c", "type": "run_command", "command": "echo hi"},
        ], allow_commands=["echo"]))
        self.assertEqual(wf.steps[0].config["command"], "echo hi")


if __name__ == "__main__":
    unittest.main()
