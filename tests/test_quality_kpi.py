import unittest
from quality_kpi import classify, summarize

class QualityKpiTests(unittest.TestCase):
    def test_exact_status(self):
        self.assertEqual(classify(dict(product_identity_text="12 Collector Boosters English", status="uitverkocht", eigen_site=True)), "A")
    def test_homepage_not_success(self):
        self.assertEqual(classify(dict(eigen_site=True, status="onbekend")), "D")
    def test_conflict(self):
        self.assertEqual(classify(dict(product_identity_text="12 Collector Boosters English", status="uitverkocht", eigen_site=True, bewijs_conflict=True)), "D")
    def test_unreached_and_unknown(self):
        self.assertEqual(classify(dict(poging=True, eigen_site=False)), "E")
        self.assertEqual(classify({}), "U")
    def test_denominator(self):
        rows=[dict(id=1,land="NL",fysieke_lgs_status="ja",eigen_site=True),dict(id=2,land="DE",poging=True,eigen_site=False)]
        s=summarize(rows)
        self.assertEqual(s["total"]["planned"],2)
        self.assertEqual(s["p0_physical"]["planned"],1)
        self.assertEqual(s["total"]["effective_lower_bound"],0)
        self.assertFalse(s["total"]["complete_measurement"])
        with self.assertRaises(ValueError):
            summarize(rows+rows)

    def test_catalogue_and_alternative_guards(self):
        stamp = "2026-12-04T14:00:00+00:00"
        row = dict(eigen_site=True, checked_at=stamp, quality_merchant_domain="example.com")
        obs = dict(kind="catalogue_query", provider="woo", url="https://example.com/wp-json/wc/store/v1/products", query="Into the Inkdark", checked_at=stamp, items=0, limit=20, match=False, scope_verified=True)
        self.assertEqual(classify(row | {"quality_catalogue_observations":[obs]}), "B")
        for change in (dict(scope_verified=False), dict(items=20), dict(match=True), dict(url="https://other.example/products"), dict(checked_at="2026-12-04T12:00:00+00:00")):
            self.assertEqual(classify(row | {"quality_catalogue_observations":[obs | change]}), "D")
        alt = dict(kind="alternate_exact_product", provider="tinyfish_fetch", url="https://example.com/products/collector", checked_at=stamp, identity="12 Collector Boosters English", verified=True)
        self.assertEqual(classify(row | {"quality_alternative_observations":[alt]}), "C")
        self.assertEqual(classify(row | {"quality_alternative_observations":[alt | {"verified":False}]}), "D")
        self.assertEqual(classify(row | {"quality_alternative_observations":[alt], "bewijs_conflict":True}), "D")
