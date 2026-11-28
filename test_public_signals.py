import unittest
from public_signals import classify

class PublicSignalsTests(unittest.TestCase):
    def test_announcement(self):
        for text in ("Into the Inkdark Collector Box preorder tomorrow", "In die Dunkeltinte Collector Display Vorbestellung", "In de donkere inkt collector voorbestellen"):
            self.assertEqual(classify(text), "verify_announcement")
    def test_negative(self):
        self.assertEqual(classify("Into the Inkdark Collector preorder sold out"), "unavailable_hint")
    def test_wrong_set(self):
        self.assertEqual(classify("Into the Inklands Collector preorder"), "irrelevant")
    def test_standard_booster(self):
        self.assertEqual(classify("Into the Inkdark booster preorder"), "irrelevant")
    def test_mention(self):
        self.assertEqual(classify("Into the Inkdark Collector"), "product_mention")
