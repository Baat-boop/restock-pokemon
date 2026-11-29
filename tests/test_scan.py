"""Tests hors ligne du scanner : filtres, lecture de fiche, déclenchement des alertes."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scanner"))
import scan  # noqa: E402

ETB = {"name": "ETB", "enabled": True, "maxPrice": 65,
       "keywords": ["30e|30eme|30 ans|30th|anniversaire|celebration", "dresseur d elite|etb"],
       "exclude": ["descelle|occasion"]}


def prod(status, price=55.0, title="POKEMON 30ÈME ANNIVERSAIRE COFFRET DRESSEUR D'ÉLITE", url="https://x.test/etb"):
    return scan.product("joueclub", title, url, status, price)


class Filters(unittest.TestCase):
    def test_match(self):
        self.assertTrue(scan.match_one(prod(scan.OUT), ETB))

    def test_30_boosters_is_not_30_ans(self):
        p = prod(scan.OUT, title="Pokemon - Ninja Spinner - 30 Boosters Display")
        self.assertFalse(scan.match_one(p, {**ETB, "keywords": ["30e|30 ans|anniversaire", "display"]}))

    def test_exclude(self):
        self.assertFalse(scan.match_one(prod(scan.OUT, title="ETB 30 ans descellé"), ETB))

    def test_disabled(self):
        self.assertFalse(scan.match_one(prod(scan.OUT), {**ETB, "enabled": False}))


class GenericPage(unittest.TestCase):
    def test_jsonld(self):
        page = '<script type="application/ld+json">{"@type":"Product","name":"ETB","offers":{"price":"54.99","availability":"https://schema.org/InStock"}}</script>'
        self.assertEqual(scan.parse_generic(page), (scan.IN_STOCK, 54.99, "ETB"))

    def test_microdata_out(self):
        page = '<meta itemprop="availability" content="https://schema.org/OutOfStock"><meta itemprop="price" content="10">'
        self.assertEqual(scan.parse_generic(page)[:2], (scan.OUT, 10.0))


class Alerts(unittest.TestCase):
    def run_once(self, status, price=55.0):
        scan.SOURCES = {"joueclub": ("JouéClub", lambda w: [prod(status, price)])}
        sent = []
        scan.send_discord = lambda alerts: sent.extend(alerts)
        scan.main()
        return sent

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        scan.DATA = self.tmp
        scan.WATCH_FILE, scan.STATUS_FILE, scan.HISTORY_FILE = (self.tmp / f for f in ("w.json", "s.json", "h.json"))
        scan.WATCH_FILE.write_text(json.dumps({"settings": {"sites": ["joueclub"]}, "watches": [ETB]}), encoding="utf-8")

    def test_restock_alert_once(self):
        self.assertEqual(self.run_once(scan.OUT), [])            # 1er passage : rien
        self.assertEqual(len(self.run_once(scan.IN_STOCK)), 1)   # retour en stock : alerte
        self.assertEqual(self.run_once(scan.IN_STOCK), [])       # toujours en stock : pas de doublon
        hist = json.loads(scan.HISTORY_FILE.read_text(encoding="utf-8"))["events"]
        self.assertEqual(hist[-1]["to"], scan.IN_STOCK)

    def test_no_alert_above_max_price(self):
        self.run_once(scan.OUT)
        self.assertEqual(self.run_once(scan.IN_STOCK, price=120.0), [])

    def test_first_run_silent(self):
        self.assertEqual(self.run_once(scan.IN_STOCK), [])


if __name__ == "__main__":
    unittest.main()
