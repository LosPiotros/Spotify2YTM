"""Matcher regression corpus (tests/matcher_corpus.py): no wrong automatic match, obvious cases accepted."""

import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from matcher_corpus import CASES, outcome  # noqa: E402

from s2y.matcher import Matcher  # noqa: E402


class MatcherRegressionCorpus(unittest.TestCase):
    def test_every_case(self):
        m = Matcher(None, delay_s=0)
        for case in CASES:
            with self.subTest(category=case.category, case=case.name):
                status, ranked = m.rescore(case.track, list(case.cands))
                result = outcome(case, status, ranked)
                self.assertNotEqual(result, "FP", "a wrong song would be accepted automatically")
                self.assertNotEqual(result, "MISS", "the right song is not even offered for review")
                if case.need_auto:
                    self.assertIn(result, ("TP", "TN"))

    def test_corpus_covers_all_categories(self):
        cats = Counter(c.category for c in CASES)
        for needed in (
            "similar titles",
            "multiple artists",
            "cover/remix/live/karaoke/sped up",
            "album/radio versions",
            "bad metadata",
            "fan uploads",
            "no ISRC",
        ):
            self.assertGreaterEqual(cats[needed], 2, needed)


if __name__ == "__main__":
    unittest.main()
