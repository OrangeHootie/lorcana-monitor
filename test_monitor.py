import unittest
import monitor as m

class MonitorTests(unittest.TestCase):
    def test_names(self):
        for name in ["Into the Inkdark Collector Booster Box","In die Dunkeltinte Collector Display","Encre sombre présentoir de boosters collector"]:
            self.assertTrue(m.EXACT.search(name),name)
            self.assertTrue(m.COLLECTOR.search(name),name)
    def test_packs_language(self):
        for text in ["12 Collector Boosters Engels","12x Collector Boosters Englisch","12 boosters collector anglais"]:
            self.assertTrue(m.PACKS.search(text),text)
            self.assertTrue(m.ENGLISH.search(text),text)
    def test_fetch(self):
        store={"domein":"example.com"}
        result={"status":"onbekend"}
        hit={"url":"https://example.com/product","title":"Into the Inkdark Collector Booster Box","text":"12 Collector Boosters Engels. In winkelwagen."}
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"kans_onvolledig")
        hit["text"]="12 Collector Boosters Engels. UITVERKOCHT"
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"uitverkocht")
        hit["text"]="12 Collector Boosters Engels. Prijs en voorraad volgen."
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"binnenkort")
        hit["text"]="12 cards English"
        self.assertEqual(m.apply_fetch(store,result.copy(),[hit])["status"],"onbekend")
    def test_foreign_domain(self):
        self.assertFalse(m.same_site("example.com","example.com.evil.org"))

if __name__=="__main__":
    unittest.main()
