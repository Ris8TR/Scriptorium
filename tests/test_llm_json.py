"""JSON written by an LLM (app/utils.py loads_llm_json). Stdlib only."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

from utils import MAX_JSON_DEPTH, loads_llm_json  # noqa: E402


class LoadsLlmJsonTest(unittest.TestCase):
    def test_normal_entries(self):
        entries = [{"speaker": "ANNA", "text": 'Lei disse: "[[[" e rise. \\ {', "instruct": ""}] * 500
        self.assertEqual(loads_llm_json(json.dumps(entries)), entries)

    def test_brackets_inside_strings_do_not_count(self):
        text = json.dumps(["[" * 5000, '\\"' + "{" * 5000])
        self.assertEqual(loads_llm_json(text), json.loads(text))

    def test_deep_nesting_is_a_json_error(self):
        """The same error on every Python: not RecursionError, not a monster list."""
        for n in (MAX_JSON_DEPTH + 1, 3000, 200000):
            for text in ("[" * n + "]" * n, "[" * n, '{"a":' * n):
                with self.subTest(n=n, start=text[:5]), self.assertRaises(json.JSONDecodeError):
                    loads_llm_json(text)

    def test_allowed_depth(self):
        text = "[" * MAX_JSON_DEPTH + "]" * MAX_JSON_DEPTH
        self.assertEqual(loads_llm_json(text), json.loads(text))

    def test_broken_json_still_fails_normally(self):
        for text in ('[{"speaker": "A" "text": "x"}]', '["unclosed', "]]]", ""):
            with self.subTest(text=text), self.assertRaises(json.JSONDecodeError):
                loads_llm_json(text)


if __name__ == "__main__":
    unittest.main()
