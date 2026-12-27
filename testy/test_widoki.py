"""Prawdziwe ekrany programu dla kont z dwóch firm: każda widzi tylko swoje listy. Dane są zmyślone."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

KATALOG = Path(__file__).resolve().parent.parent
os.environ.setdefault("BAZA_KLIENTOW_DANE", tempfile.mkdtemp())
os.environ.pop("BAZA_KLIENTOW_HASLO", None)
sys.path.insert(0, str(KATALOG))

from streamlit.testing.v1 import AppTest  # noqa: E402

import rdzen  # noqa: E402


class Widoki(unittest.TestCase):
    def setUp(self):
        katalog = tempfile.TemporaryDirectory()
        self.addCleanup(katalog.cleanup)
        dane = Path(katalog.name)
        for nazwa, wartosc in (("DANE", dane), ("PLIK_BAZY", dane / "baza.db"), ("PLIK_KLUCZY", dane / "klucze.json"),
                               ("KLUCZE_W_PLIKU", True), ("MIN_WOLNE_MB", 0), ("KONTA_WYMAGANE", True)):
            p = mock.patch.object(rdzen, nazwa, wartosc)
            p.start()
            self.addCleanup(p.stop)
        self.db = rdzen.polacz()
        self.addCleanup(self.db.close)
        for login, firma, rola in (("ala", "Firma A", "user"), ("adam", "Firma A", "user"),
                                   ("bartek", "Firma B", "user"), ("szef", "Serwer", "admin")):
            rdzen.dodaj_konto(self.db, login, rola, firma=firma)
        self.db.execute("UPDATE konta SET musi_zmienic = 0")
        self.listy = {}
        for login, nazwa in (("ala", "Piekarnie Ali"), ("bartek", "Cukiernie Bartka")):
            z = rdzen.nowe_zadanie(self.db, nazwa, "plik", {}, 0, wlasciciel=login)
            rdzen.zapisz_rekord(self.db, {"zrodlo": "plik", "id_zrodla": "1", "nazwa": f"Klient {login}"}, z)
            self.db.execute("UPDATE zadania SET status = 'wstrzymane', pobrano = 1 WHERE id = ?", (z,))
            self.listy[login] = z
        self.db.commit()

    def otworz(self, login, strona):
        at = AppTest.from_file(str(KATALOG / "app.py"), default_timeout=30)
        at.session_state["konto"] = login
        at.run()
        at.sidebar.radio[0].set_value(next(o for o in at.sidebar.radio[0].options if strona in o)).run()
        self.assertFalse(at.exception, at.exception)
        return at

    @staticmethod
    def tekst(at):
        return " ".join(str(e.value) for rodzaj in (at.markdown, at.caption, at.info) for e in rodzaj)

    def test_pobieranie_pokazuje_tylko_listy_wlasnej_firmy(self):
        for login, swoja, cudza in (("ala", "Piekarnie Ali", "Cukiernie Bartka"),
                                    ("adam", "Piekarnie Ali", "Cukiernie Bartka"),
                                    ("bartek", "Cukiernie Bartka", "Piekarnie Ali")):
            tekst = self.tekst(self.otworz(login, "Pobieranie"))
            self.assertIn(swoja, tekst, login)
            self.assertNotIn(cudza, tekst, login)
        tekst = self.tekst(self.otworz("szef", "Pobieranie"))  # administrator też widzi tylko swoją firmę
        self.assertNotIn("Piekarnie Ali", tekst)
        self.assertIn("Brak zadań", tekst)

    def test_baza_firm_i_usuwanie(self):
        at = self.otworz("adam", "Baza firm")
        self.assertEqual(list(at.dataframe[0].value["Nazwa firmy"]), ["Klient ala"])
        for pole in at.multiselect:
            self.assertNotIn("Cukiernie Bartka", " ".join(pole.options))
        self.assertIn("Baza jest pusta", self.tekst(self.otworz("szef", "Baza firm")))

    def test_usuniecie_z_ekranu_dotyczy_wlasnej_listy(self):
        at = self.otworz("bartek", "Pobieranie")
        self.assertNotIn(f"usun{self.listy['ala']}", [b.key for b in at.button])
        at.button(key=f"usun{self.listy['bartek']}").click().run()
        self.assertFalse(at.exception)
        self.assertEqual([z["id"] for z in self.db.execute("SELECT id FROM zadania")], [self.listy["ala"]])

    def test_firma_widoczna_na_stronach_kont(self):
        self.assertIn("Firma A", self.tekst(self.otworz("ala", "Moje konto")))
        at = self.otworz("szef", "Konta")
        self.assertIn("Firma: Firma B", self.tekst(at))


if __name__ == "__main__":
    unittest.main()
