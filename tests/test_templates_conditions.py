"""Tests for template rendering and ``when:`` conditions."""

import unittest

from agentflow.conditions import ConditionError, evaluate
from agentflow.templates import TemplateError, render


class TestTemplates(unittest.TestCase):
    def test_simple_variable(self):
        self.assertEqual(render("Hello {{vars.name}}", {"vars": {"name": "Lavish"}}),
                         "Hello Lavish")

    def test_dotted_step_output(self):
        ctx = {"steps": {"fetch": {"body": "page text", "status": 200}}}
        self.assertEqual(render("{{steps.fetch.body}}", ctx), "page text")
        self.assertEqual(render("status {{steps.fetch.status}}", ctx), "status 200")

    def test_missing_variable_raises(self):
        with self.assertRaises(TemplateError):
            render("{{vars.nope}}", {"vars": {}})

    def test_bool_and_none(self):
        self.assertEqual(render("{{vars.flag}}", {"vars": {"flag": True}}), "true")
        self.assertEqual(render("x{{vars.empty}}y", {"vars": {"empty": None}}), "xy")

    def test_multiple_variables(self):
        ctx = {"vars": {"a": "1", "b": "2"}}
        self.assertEqual(render("{{vars.a}}+{{vars.b}}", ctx), "1+2")

    def test_no_template_unchanged(self):
        self.assertEqual(render("plain text", {}), "plain text")


class TestConditions(unittest.TestCase):
    def setUp(self):
        self.ctx = {
            "steps": {
                "fetch": {"status": 200, "body": "hello CVE world"},
                "check": {"result": True},
            },
            "vars": {"env": "prod"},
        }

    def test_equality(self):
        self.assertTrue(evaluate("steps.fetch.status == 200", self.ctx))
        self.assertFalse(evaluate("steps.fetch.status == 404", self.ctx))

    def test_inequality_and_comparison(self):
        self.assertTrue(evaluate("steps.fetch.status != 404", self.ctx))
        self.assertTrue(evaluate("steps.fetch.status >= 200", self.ctx))
        self.assertTrue(evaluate("steps.fetch.status < 300", self.ctx))

    def test_contains(self):
        self.assertTrue(evaluate('steps.fetch.body contains "CVE"', self.ctx))
        self.assertFalse(evaluate('steps.fetch.body contains "RCE"', self.ctx))

    def test_not_contains(self):
        self.assertTrue(evaluate('steps.fetch.body not contains "RCE"', self.ctx))
        self.assertFalse(evaluate('steps.fetch.body not contains "CVE"', self.ctx))

    def test_boolean_ops(self):
        self.assertTrue(evaluate(
            "steps.fetch.status == 200 and steps.check.result == true", self.ctx))
        self.assertTrue(evaluate(
            "steps.fetch.status == 404 or steps.check.result == true", self.ctx))
        self.assertFalse(evaluate("not steps.check.result == true", self.ctx))

    def test_parentheses(self):
        self.assertTrue(evaluate(
            "(steps.fetch.status == 404 or steps.fetch.status == 200) "
            "and vars.env == 'prod'", self.ctx))

    def test_string_variable(self):
        self.assertTrue(evaluate("vars.env == 'prod'", self.ctx))
        self.assertTrue(evaluate('vars.env == "prod"', self.ctx))

    def test_unknown_variable_raises(self):
        with self.assertRaises(ConditionError):
            evaluate("steps.nope.status == 200", self.ctx)

    def test_bad_syntax_raises(self):
        with self.assertRaises(ConditionError):
            evaluate("steps.fetch.status ==", self.ctx)
        with self.assertRaises(ConditionError):
            evaluate("(steps.fetch.status == 200", self.ctx)

    def test_type_mismatch_comparison_raises(self):
        with self.assertRaises(ConditionError):
            evaluate("steps.fetch.body < 5", self.ctx)


if __name__ == "__main__":
    unittest.main()
