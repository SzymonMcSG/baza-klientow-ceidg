"""Wstęga autora i licencja: bez ważnego podpisu wstęga zajmuje pół ekranu na każdej stronie."""
import base64
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("BAZA_KLIENTOW_DANE", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import licencja  # noqa: E402
import rdzen  # noqa: E402

KLUCZ = Ed25519PrivateKey.generate()  # klucz tylko do testów


def wystaw(klucz=KLUCZ, **pola):
    tresc = json.dumps({"program": "baza-klientow-ceidg", "dla": "Test", "wazna_do": None, "wstega": "brak", **pola}).encode()
    return ".".join(base64.urlsafe_b64encode(c).decode().rstrip("=") for c in (tresc, klucz.sign(tresc)))


class Licencja(unittest.TestCase):
    def setUp(self):
        katalog = tempfile.TemporaryDirectory()
        self.addCleanup(katalog.cleanup)
        self.katalog = Path(katalog.name)
        self.plik = self.katalog / "licencja.txt"
        publiczny = base64.b64encode(KLUCZ.public_key().public_bytes_raw()).decode()
        for nazwa, wartosc in (("PLIK", self.plik), ("KLUCZ_PUBLICZNY", publiczny)):
            p = mock.patch.object(licencja, nazwa, wartosc)
            p.start()
            self.addCleanup(p.stop)

    def test_bez_licencji_pol_ekranu(self):
        self.assertEqual(licencja.rozmiar(), "pol_ekranu")
        self.assertIn("width:max(50vw", licencja.styl())
        self.assertIn("pointer-events:none", licencja.styl())

    def test_wazna_licencja(self):
        self.plik.write_text(wystaw() + "\n")
        self.assertEqual(licencja.styl(), "")
        self.plik.write_text(wystaw(wstega="rog"))
        self.assertIn("width:clamp(", licencja.styl())

    def test_nieprawidlowa_licencja_nic_nie_daje(self):
        dobra = wystaw()
        podmieniona = base64.urlsafe_b64encode(b'{"program":"baza-klientow-ceidg","wstega":"brak"}').decode()
        wczoraj = (date.today() - timedelta(days=1)).isoformat()
        for opis, tekst in (("pusta", ""), ("śmieci", "a.b.c"), ("nie base64", "ąę.ół"),
                            ("cudzy klucz", wystaw(Ed25519PrivateKey.generate())),
                            ("zmieniona treść", podmieniona + "." + dobra.split(".")[1]),
                            ("wygasła", wystaw(wazna_do=wczoraj)), ("inny program", wystaw(program="inny")),
                            ("nieznany rozmiar", wystaw(wstega="ukryta"))):
            self.plik.write_text(tekst, encoding="utf-8")
            self.assertEqual(licencja.rozmiar(), "pol_ekranu", opis)

    def test_wazna_do_dzisiaj_jeszcze_dziala(self):
        self.plik.write_text(wystaw(wazna_do=date.today().isoformat()))
        self.assertEqual(licencja.rozmiar(), "brak")

    def test_usuniecie_lub_podmiana_wstegi_zatrzymuje_program(self):
        inna = self.katalog / "inna.webp"
        inna.write_bytes(b"pusty obrazek")
        for grafika in (inna, self.katalog / "nie-ma.webp"):
            with mock.patch.object(licencja, "GRAFIKA", grafika):
                with self.assertRaises(licencja.BladLicencji):
                    rdzen.polacz()
                self.plik.write_text(wystaw())
                licencja.sprawdz()  # z licencją bez wstęgi plik nie jest potrzebny
                self.plik.unlink()


class Strony(unittest.TestCase):
    """Uruchamia prawdziwą aplikację (bez przeglądarki) i szuka wstęgi na każdej stronie."""

    def aplikacja(self):
        from streamlit.testing.v1 import AppTest
        return AppTest.from_file(str(Path(licencja.__file__).with_name("app.py")), default_timeout=30).run()

    def test_wstega_na_kazdej_stronie(self):
        with mock.patch.object(licencja, "PLIK", Path("nie-ma-takiego-pliku")), mock.patch("streamlit.html") as html, \
                mock.patch.object(rdzen, "KLUCZE_W_PLIKU", True):  # bez sejfu systemowego, którego serwer testów nie ma
            app = self.aplikacja()
            strony = app.sidebar.radio[0].options
            self.assertGreaterEqual(len(strony), 4)
            for strona in strony:
                html.reset_mock()
                app.sidebar.radio[0].set_value(strona).run()
                self.assertFalse(app.exception, strona)
                self.assertIn("max(50vw", html.call_args_list[0].args[0], strona)


if __name__ == "__main__":
    unittest.main()
