"""Pobieranie z CEIDG na udawanym serwerze API - bez tokenu, bez sieci i bez prawdziwych firm."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("BAZA_KLIENTOW_DANE", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rdzen import BladKlucza  # noqa: E402
from zrodla import ceidg  # noqa: E402

TOKEN = "token-testowy"


class Odpowiedz:
    def __init__(self, kod=200, dane=None, tekst=""):
        self.status_code, self._dane, self.text = kod, dane, tekst

    def json(self):
        if self._dane is None:
            raise ValueError("to nie jest JSON")
        return self._dane

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class UdawaneApi:
    """Zachowuje się jak /firmy i /firma: zakres dat, strony po 25, na ostatniej stronie next == self."""

    def __init__(self, ile):
        self.firmy = [{"id": f"id-{i:04d}", "nazwa": f"Firma {i}", "status": "AKTYWNY",
                       "dataRozpoczecia": (date(2000, 1, 1) + timedelta(days=7 * i)).isoformat(),
                       "wlasciciel": {"imie": "Jan", "nazwisko": "Testowy", "nip": f"{i:010d}"}} for i in range(ile)]
        self.zapytania = []
        self.kolejka = []  # odpowiedzi podane przed właściwymi (np. 429)

    def get(self, url, params=None, timeout=None):
        self.zapytania.append((url, list(params or [])))
        if self.kolejka:
            return self.kolejka.pop(0)
        if url.endswith("/firma"):
            ids = [w for k, w in params if k == "ids"]
            assert len(ids) <= ceidg.MAKS_IDS
            return Odpowiedz(dane={"firma": [
                {"id": i, "email": f"{i}@example.com", "pkdGlowny": {"kod": "10.71.Z", "nazwa": "Pieczywo"},
                 "pkd": [{"kod": "10.71.Z"}]} for i in ids]})
        if "?" in url:
            p = dict(x.split("=") for x in url.split("?")[1].split("&"))
            od, do, strona = p["dataod"], p["datado"], int(p["page"])
        else:
            p = dict(params)
            od, do, strona = p["dataod"], p["datado"], 0
        pasuja = [f for f in self.firmy if od <= f["dataRozpoczecia"] <= do]
        if not pasuja:
            return Odpowiedz(204)
        n = ceidg.LIMIT_STRONY
        ostatnia = (len(pasuja) - 1) // n
        link = lambda s: f"{ceidg.API}/firmy?dataod={od}&datado={do}&page={s}"  # noqa: E731
        return Odpowiedz(dane={"count": len(pasuja), "firmy": pasuja[strona * n:(strona + 1) * n],
                               "links": {"self": link(strona), "next": link(min(strona + 1, ostatnia))}})


class Pobieranie(unittest.TestCase):
    def setUp(self):
        for nazwa, wartosc in (("ODSTEP_S", 0), ("PAUZA_429_S", 0)):
            p = mock.patch.object(ceidg, nazwa, wartosc)
            p.start()
            self.addCleanup(p.stop)
        self.zrodlo = ceidg.Ceidg()
        self.p = {"branze": ["Pieczywo i ciastka"]}

    def pobierz(self, api, stan=None, p=None, komunikaty=None):
        with mock.patch.object(ceidg.requests, "Session") as sesja:
            sesja.return_value.get = api.get
            sesja.return_value.headers = {}
            zapisz = komunikaty.append if komunikaty is not None else lambda _: None
            return list(self.zrodlo.pobierz(p or self.p, {"token": TOKEN}, {} if stan is None else stan, zapisz))

    def test_dzieli_zakres_dat_i_nic_nie_gubi(self):
        api = UdawaneApi(900)
        rekordy = self.pobierz(api)
        self.assertEqual(sorted(r["id_zrodla"] for r in rekordy), sorted(f["id"].upper() for f in api.firmy))
        listy = [dict(p) for u, p in api.zapytania if u.endswith("/firmy")]
        self.assertGreater(len(listy), 1, "900 firm przekracza próg, więc zakres musi zostać podzielony")

    def test_wznowienie_pomija_gotowe_zakresy(self):
        stan = {}
        self.pobierz(UdawaneApi(300), stan)
        api = UdawaneApi(300)
        self.assertEqual(self.pobierz(api, stan), [])
        self.assertFalse([u for u, _ in api.zapytania if u.endswith("/firma")])

    def test_rekord_ma_kontakt_i_ocene(self):
        r = self.pobierz(UdawaneApi(1))[0]
        self.assertEqual((r["email"], r["pkd_glowny"], r["dopasowanie"][0]), ("id-0000@example.com", "1071Z", "A"))

    def test_limit_zapytan_czeka_i_ponawia(self):
        api, komunikaty = UdawaneApi(3), []
        api.kolejka = [Odpowiedz(429)]
        self.assertEqual(len(self.pobierz(api, komunikaty=komunikaty)), 3)
        self.assertTrue(any("Limit zapytań" in k for k in komunikaty))

    def test_odrzucony_token(self):
        api = UdawaneApi(3)
        api.kolejka = [Odpowiedz(401)]
        with self.assertRaises(BladKlucza):
            self.pobierz(api)

    def test_brak_tokenu(self):
        with self.assertRaises(BladKlucza):
            list(self.zrodlo.pobierz(self.p, {}, {}, lambda _: None))

    def test_link_spoza_api_nie_dostaje_tokenu(self):
        api = UdawaneApi(3)
        obcy = api.get("x/firmy", [("dataod", "1900-01-01"), ("datado", "2100-01-01")])
        obcy._dane["links"]["next"] = "https://example.com/firmy?page=1"
        api.zapytania.clear()
        api.kolejka = [obcy]
        self.pobierz(api)
        self.assertFalse([u for u, _ in api.zapytania if "example.com" in u])

    def test_najwyzej_piec_wartosci_w_zapytaniu(self):
        p = {"branze": ["Półprodukty spożywcze"], "wojewodztwa": ceidg.WOJEWODZTWA}
        for baza, _ in self.zrodlo._zapytania(p):
            self.assertLessEqual(sum(k == "pkd" for k, _ in baza), 5)
            self.assertLessEqual(sum(k == "wojewodztwo" for k, _ in baza), 5)

    def test_wlasne_kody_pkd(self):
        self.assertEqual(self.zrodlo._kody({"pkd_dodatkowe": "10.73.Z, 1085z; bzdura"}), ["1073Z", "1085Z"])


if __name__ == "__main__":
    unittest.main()
