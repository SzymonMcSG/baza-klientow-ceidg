"""Ocena dopasowania, konta, klucze API, listy i import plików. Wszystkie dane są zmyślone."""
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("BAZA_KLIENTOW_DANE", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rdzen  # noqa: E402
from ocena import ocen  # noqa: E402
from zrodla import ZRODLA  # noqa: E402
from zrodla.plik import Plik  # noqa: E402

DOCELOWE = {"1071Z", "1072Z"}
SLOWA = r"piekar|cukierni"


class Ocena(unittest.TestCase):
    def poziom(self, glowny="", wszystkie="", nazwa="Firma", pomin=()):
        rek = {"nazwa": nazwa, "pkd_glowny": glowny, "pkd_wszystkie": wszystkie}
        return ocen(rek, DOCELOWE, SLOWA, pomin)["dopasowanie"].split(" ")[0]

    def test_poziomy(self):
        duzo = ",".join(f"{6000 + i}Z" for i in range(31))
        for oczekiwany, dane in (
                ("A", dict(glowny="1071Z", wszystkie="1071Z")),
                ("B", dict(glowny="4711Z", wszystkie="4711Z,1071Z", nazwa="Piekarnia Kłos")),
                ("C", dict(glowny="1082Z", wszystkie="1082Z")),
                ("D", dict(glowny="5610A", wszystkie="5610A")),
                ("E", dict(glowny="6920Z", wszystkie="6920Z,1071Z")),
                ("X", dict(glowny="6920Z", wszystkie=duzo)),
                ("X", dict(glowny="6920Z", wszystkie="6920Z,6201Z,6202Z,1071Z")),
                ("X", dict())):
            self.assertEqual(self.poziom(**dane), oczekiwany, dane)

    def test_nazwisko_nie_swiadczy_o_branzy(self):
        dane = dict(glowny="4120Z", wszystkie="4120Z", nazwa="Jan Piekarski Usługi Budowlane")
        self.assertEqual(self.poziom(**dane), "B")
        self.assertEqual(self.poziom(**dane, pomin=["Jan", "Piekarski"]), "X")


class ZBaza(unittest.TestCase):
    def setUp(self):
        self.katalog = tempfile.TemporaryDirectory()
        self.addCleanup(self.katalog.cleanup)
        dane = Path(self.katalog.name)
        for nazwa, wartosc in (("DANE", dane), ("PLIK_BAZY", dane / "baza.db"), ("PLIK_KLUCZY", dane / "klucze.json"),
                               ("KLUCZE_W_PLIKU", True), ("MIN_WOLNE_MB", 0)):
            p = mock.patch.object(rdzen, nazwa, wartosc)
            p.start()
            self.addCleanup(p.stop)
        self.db = rdzen.polacz()
        self.addCleanup(self.db.close)


class Konta(ZBaza):
    def test_haslo_startowe_i_logowanie(self):
        haslo = rdzen.dodaj_konto(self.db, "ala")
        self.assertNotIn(haslo, rdzen.konto(self.db, "ala")["haslo"])
        konto, blad = rdzen.zaloguj(self.db, "ALA", haslo)
        self.assertEqual((konto["login"], konto["musi_zmienic"], blad), ("ala", 1, ""))

    def test_blokada_po_pieciu_bledach(self):
        haslo = rdzen.dodaj_konto(self.db, "ala")
        for _ in range(rdzen.MAKS_PROB):
            self.assertIsNone(rdzen.zaloguj(self.db, "ala", "zle-haslo")[0])
        konto, blad = rdzen.zaloguj(self.db, "ala", haslo)
        self.assertIsNone(konto)
        self.assertIn("Za dużo nieudanych prób", blad)

    def test_komunikat_nie_zdradza_czy_login_istnieje(self):
        rdzen.dodaj_konto(self.db, "ala")
        self.assertEqual(rdzen.zaloguj(self.db, "ala", "zle")[1], rdzen.zaloguj(self.db, "nikt", "zle")[1])

    def test_link_resetu_dziala_raz_i_wygasa(self):
        rdzen.dodaj_konto(self.db, "ala")
        rdzen.ustaw_email(self.db, "ala", "ala@example.com")
        listy = []
        with mock.patch.multiple(rdzen, KONTA_WYMAGANE=True, SMTP="127.0.0.1:25", ADRES_PROGRAMU="https://example.com/",
                                 _wyslij_w_tle=lambda do, temat, tresc: listy.append(tresc)):
            for _ in range(rdzen.RESET_LIMIT_NA_GODZINE + 2):
                rdzen.popros_o_reset(self.db, "ala@example.com")
            self.assertEqual(len(listy), rdzen.RESET_LIMIT_NA_GODZINE)
            tokeny = [t.split("?reset=")[1].split()[0] for t in listy]
            self.assertFalse(self.db.execute("SELECT 1 FROM resety_hasel WHERE skrot = ?", (tokeny[0],)).fetchone())
            self.assertIsNone(rdzen.ustaw_haslo_z_tokenu(self.db, tokeny[0], "nowe-haslo-123"))
            for t in tokeny:  # użycie jednego linku unieważnia też pozostałe
                self.assertIsNotNone(rdzen.ustaw_haslo_z_tokenu(self.db, t, "inne-haslo-123"))
            self.assertTrue(rdzen.zaloguj(self.db, "ala", "nowe-haslo-123")[0])
            self.db.execute("UPDATE resety_hasel SET uzyty = 0, wygasa = ?", (time.time() - 1,))
            self.assertIsNone(rdzen.konto_z_tokenu(self.db, tokeny[1]))


class Klucze(ZBaza):
    def test_kazde_konto_ma_wlasny_klucz(self):
        rdzen.zapisz_klucz("ceidg", "token", " abc\n def ", "ala")
        self.assertEqual(rdzen.odczytaj_klucz("ceidg", "token", "Ala"), "abcdef")
        self.assertIsNone(rdzen.odczytaj_klucz("ceidg", "token", "ola"))
        rdzen.usun_klucze_konta("ala")
        self.assertIsNone(rdzen.odczytaj_klucz("ceidg", "token", "ala"))

    @unittest.skipIf(os.name == "nt", "prawa pliku tylko w systemach uniksowych")
    def test_plik_kluczy_tylko_dla_wlasciciela(self):
        rdzen.zapisz_klucz("ceidg", "token", "abc", "ala")
        self.assertEqual(stat.S_IMODE(rdzen.PLIK_KLUCZY.stat().st_mode), 0o600)


class Listy(ZBaza):
    def lista(self, nazwa, ids):
        z = rdzen.nowe_zadanie(self.db, nazwa, "plik", {}, 0)
        for i in ids:
            rdzen.zapisz_rekord(self.db, {"zrodlo": "plik", "id_zrodla": i, "nazwa": f"Firma {i}"}, z)
        self.db.commit()
        return z

    def ile(self):
        return self.db.execute("SELECT COUNT(*) FROM rekordy").fetchone()[0]

    def test_usuniecie_listy_zostawia_wspolne_firmy(self):
        a = self.lista("a", ["1", "2"])
        self.lista("b", ["2", "3"])
        self.assertEqual(self.ile(), 3)
        rdzen.usun_zadanie(self.db, a)
        self.assertEqual(self.ile(), 2)

    def zadanie_z_pliku(self, **parametry):
        plik = Path(self.katalog.name) / "firmy.csv"
        plik.write_text("Firma;E-mail;Uwagi\nPiekarnia Test;biuro@example.com;targi\nCukiernia Test;;\n", "utf-8")
        z = rdzen.nowe_zadanie(self.db, "import", "plik", {"plik": str(plik), **parametry}, 0)
        rdzen.uruchom(z)
        rdzen._watki[z].join(20)
        return self.db.execute("SELECT * FROM zadania WHERE id = ?", (z,)).fetchone()

    def test_filtr_kontaktow(self):
        z = self.zadanie_z_pliku(**{rdzen.FILTR_KONTAKTOW: ["email"]})
        self.assertEqual((z["status"], z["pobrano"], z["pominieto"]), ("gotowe", 1, 1))

    def test_malo_miejsca_wstrzymuje(self):
        with mock.patch.object(rdzen, "MIN_WOLNE_MB", 10 ** 12):
            self.assertEqual(self.zadanie_z_pliku()["status"], "wstrzymane")


class ImportPliku(unittest.TestCase):
    def test_csv_z_excela_w_cp1250(self):
        with tempfile.TemporaryDirectory() as k:
            plik = Path(k) / "targi.csv"
            plik.write_bytes("Nazwa firmy;Imię;Nazwisko;Miejscowość;Stoisko\nLody Test;Ewa;Żak;Łódź;B12\n".encode("cp1250"))
            r = list(Plik().pobierz({"plik": str(plik)}, {}, {}, lambda _: None))
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0]["nazwa"], r[0]["osoba"], r[0]["miasto"], r[0]["dodatkowe"]),
                         ("Lody Test", "Ewa Żak", "Łódź", {"Stoisko": "B12"}))

    def test_zrodla_wczytuja_sie_same(self):
        self.assertEqual(set(ZRODLA), {"ceidg", "plik"})


if __name__ == "__main__":
    unittest.main()
