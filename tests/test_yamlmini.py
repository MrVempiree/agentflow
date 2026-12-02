"""Tests for the YAML subset parser."""

import unittest

from agentflow.yamlmini import YamlError, parse


class TestYamlMini(unittest.TestCase):
    def test_simple_mapping(self):
        self.assertEqual(parse("name: agentflow\nversion: 1\n"), {"name": "agentflow", "version": 1})

    def test_nested_mapping(self):
        data = parse("provider:\n  name: mock\n  timeout: 30\n")
        self.assertEqual(data, {"provider": {"name": "mock", "timeout": 30}})

    def test_sequence(self):
        self.assertEqual(parse("steps:\n  - a\n  - b\n"), {"steps": ["a", "b"]})

    def test_sequence_of_mappings(self):
        data = parse("steps:\n  - id: one\n    type: llm\n  - id: two\n    type: fetch_url\n")
        self.assertEqual(
            data,
            {"steps": [{"id": "one", "type": "llm"}, {"id": "two", "type": "fetch_url"}]},
        )

    def test_scalar_types(self):
        data = parse("a: true\nb: false\nc: null\nd: 42\ne: 1.5\nf: hello\n")
        self.assertEqual(data, {"a": True, "b": False, "c": None, "d": 42, "e": 1.5, "f": "hello"})

    def test_quoted_scalars(self):
        data = parse('a: "double quoted"\nb: \'single quoted\'\n')
        self.assertEqual(data, {"a": "double quoted", "b": "single quoted"})

    def test_double_quoted_escape(self):
        self.assertEqual(parse('a: "line\\nbreak"\n'), {"a": "line\nbreak"})

    def test_comments_and_blank_lines(self):
        data = parse("# top comment\n\nname: x  # trailing\nother: y\n")
        self.assertEqual(data, {"name": "x", "other": "y"})

    def test_literal_block_scalar(self):
        data = parse("prompt: |\n  line one\n  line two\n")
        self.assertEqual(data, {"prompt": "line one\nline two\n"})

    def test_literal_block_scalar_strip(self):
        data = parse("prompt: |-\n  line one\n  line two\n")
        self.assertEqual(data, {"prompt": "line one\nline two"})

    def test_folded_block_scalar(self):
        data = parse("text: >\n  one\n  two\n")
        self.assertEqual(data, {"text": "one two\n"})

    def test_flow_list(self):
        self.assertEqual(parse("cmds: [echo, date, ls]\n"), {"cmds": ["echo", "date", "ls"]})

    def test_flow_map(self):
        self.assertEqual(parse("m: {a: 1, b: two}\n"), {"m": {"a": 1, "b": "two"}})

    def test_document_marker(self):
        self.assertEqual(parse("---\nname: x\n"), {"name": "x"})

    def test_tabs_rejected(self):
        with self.assertRaises(YamlError):
            parse("a:\n\tb: 1\n")

    def test_bad_line_rejected(self):
        with self.assertRaises(YamlError):
            parse("just a bare string line\n")

    def test_empty_document(self):
        self.assertIsNone(parse(""))

    def test_deeply_nested(self):
        text = "a:\n  b:\n    c:\n      - 1\n      - 2\n"
        self.assertEqual(parse(text), {"a": {"b": {"c": [1, 2]}}})

    def test_colon_inside_quoted_value(self):
        data = parse('url: "https://example.com:8080/path"\n')
        self.assertEqual(data, {"url": "https://example.com:8080/path"})

    def test_colon_inside_plain_value(self):
        data = parse("note: time is 10:30 today\n")
        self.assertEqual(data, {"note": "time is 10:30 today"})

    def test_hash_line_inside_block_scalar_is_content(self):
        data = parse("content: |\n  # Heading\n  body text\n")
        self.assertEqual(data, {"content": "# Heading\nbody text\n"})

    def test_blank_line_inside_block_scalar(self):
        data = parse("content: |\n  first\n\n  second\n")
        self.assertEqual(data, {"content": "first\n\nsecond\n"})

    def test_block_scalar_in_sequence_item(self):
        data = parse("steps:\n  - id: save\n    content: |\n      # Title\n\n      body\n  - id: next\n")
        self.assertEqual(
            data,
            {"steps": [{"id": "save", "content": "# Title\n\nbody\n"}, {"id": "next"}]},
        )

    def test_duplicate_top_level_key_rejected(self):
        with self.assertRaises(YamlError):
            parse("name: one\nname: two\n")

    def test_duplicate_nested_key_rejected(self):
        with self.assertRaises(YamlError):
            parse("provider:\n  name: mock\n  name: openai\n")

    def test_duplicate_key_in_sequence_item_rejected(self):
        with self.assertRaises(YamlError):
            parse("steps:\n  - id: a\n    id: b\n")

    def test_duplicate_key_in_flow_map_rejected(self):
        with self.assertRaises(YamlError):
            parse("vars: {a: 1, a: 2}\n")


if __name__ == "__main__":
    unittest.main()
