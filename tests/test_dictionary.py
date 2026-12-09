import unittest

from fastapi import HTTPException

from server.dictionary import lookup


class DictionaryTest(unittest.TestCase):
    def test_flexion_and_punctuation(self):
        entry = lookup(" Improving! ", "fixture")
        self.assertEqual(entry["word"], "improve")
        self.assertTrue(entry["phonetic"])
        self.assertTrue(any("提高" in part for part in entry["meanings"]))

    def test_surface_word_keeps_independent_senses(self):
        saw = lookup("saw", "fixture")
        self.assertEqual(saw["word"], "see")
        self.assertTrue(any("锯" in part for part in saw["surfaceMeanings"]))
        self.assertEqual(lookup("could", "fixture")["word"], "could")

    def test_common_word_and_unknown(self):
        entry = lookup("reliability", "fixture")
        self.assertTrue(any("可靠性" in meaning for meaning in entry["meanings"]))
        for word, code in [("zzzzzzqqqqw", 404), ("two words", 422)]:
            with self.assertRaises(HTTPException) as failure:
                lookup(word, "fixture")
            self.assertEqual(failure.exception.status_code, code)
