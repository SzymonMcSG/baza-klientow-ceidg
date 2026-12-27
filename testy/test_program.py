"""Ocena dopasowania, konta, klucze API, listy i import plików. Wszystkie dane są zmyślone."""
import os
import sqlite3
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
        haslo = rdzen.dodaj_konto(self.db, "ala", firma="Firma A")
        self.assertNotIn(haslo, rdzen.konto(self.db, "ala")["haslo"])
        konto, blad = rdzen.zaloguj(self.db, "ALA", haslo)
        self.assertEqual((konto["login"], konto["musi_zmienic"], blad), ("ala", 1, ""))

    def test_blokada_po_pieciu_bledach(self):
        haslo = rdzen.dodaj_konto(self.db, "ala", firma="Firma A")
        for _ in range(rdzen.MAKS_PROB):
            self.assertIsNone(rdzen.zaloguj(self.db, "ala", "zle-haslo")[0])
        konto, blad = rdzen.zaloguj(self.db, "ala", haslo)
        self.assertIsNone(konto)
        self.assertIn("Za dużo nieudanych prób", blad)

    def test_komunikat_nie_zdradza_czy_login_istnieje(self):
        rdzen.dodaj_konto(self.db, "ala", firma="Firma A")
        self.assertEqual(rdzen.zaloguj(self.db, "ala", "zle")[1], rdzen.zaloguj(self.db, "nikt", "zle")[1])

    def test_link_resetu_dziala_raz_i_wygasa(self):
        rdzen.dodaj_konto(self.db, "ala", firma="Firma A")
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
        rdzen.usun_zadanie(self.db, a, "")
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


class RozdzielenieFirm(ZBaza):
    """Ala i Adam są z Firmy A, Bartek z Firmy B."""

    def setUp(self):
        super().setUp()
        for login, firma in (("ala", "Firma A"), ("adam", "firma  a"), ("bartek", "Firma B")):
            rdzen.dodaj_konto(self.db, login, firma=firma)

    def lista(self, wlasciciel, ids, uwagi=""):
        z = rdzen.nowe_zadanie(self.db, f"lista {wlasciciel}", "plik", {}, 0, wlasciciel=wlasciciel)
        for i in ids:
            rdzen.zapisz_rekord(self.db, {"zrodlo": "plik", "id_zrodla": i, "nazwa": f"{i}{uwagi}"}, z)
        self.db.commit()
        return z

    def rekordy(self, firma):
        return {r["nazwa"] for r in self.db.execute("SELECT nazwa FROM rekordy WHERE firma = ?", (firma,))}

    def test_firma_obowiazkowa_i_bez_wielkosci_liter(self):
        self.assertEqual(rdzen.konto(self.db, "adam")["firma"], "Firma A")
        self.assertEqual(rdzen.firmy(self.db), {"Firma A": (2, 0), "Firma B": (1, 0)})
        with self.assertRaises(ValueError):
            rdzen.dodaj_konto(self.db, "ola", firma="  ")
        with self.assertRaises(TypeError):  # stare wywołanie bez firmy ma się nie udać, a nie trafić do wspólnej
            rdzen.dodaj_konto(self.db, "ola", "user")
        self.assertEqual(rdzen.osobna_firma(self.db, "ola"), "ola")
        self.assertEqual(rdzen.osobna_firma(self.db, "firma b"), "firma b (2)")
        self.db.execute("UPDATE konta SET firma = '' WHERE login = 'ala'")
        with self.assertRaises(ValueError):
            rdzen.nowe_zadanie(self.db, "x", "plik", {}, 0, wlasciciel="ala")

    def test_ta_sama_firma_z_rejestru_ma_osobny_rekord(self):
        self.lista("ala", ["1", "2"], " u A")
        self.lista("bartek", ["2", "3"], " u B")
        self.assertEqual(self.rekordy("Firma A"), {"1 u A", "2 u A"})
        self.assertEqual(self.rekordy("Firma B"), {"2 u B", "3 u B"})

    def test_cudzej_listy_nie_mozna_usunac_wstrzymac_ani_wznowic(self):
        z = self.lista("ala", ["1"])
        with mock.patch.object(rdzen, "uruchom") as uruchom:
            for proba in (lambda: rdzen.usun_zadanie(self.db, z, "Firma B"),
                          lambda: rdzen.wstrzymaj(self.db, z, "Firma B"),
                          lambda: rdzen.wznow(self.db, z, "Firma B", "bartek")):
                with self.assertRaises(rdzen.BrakListy):
                    proba()
            uruchom.assert_not_called()
        self.assertEqual(self.db.execute("SELECT wlasciciel FROM zadania").fetchone()[0], "ala")
        rdzen.usun_zadanie(self.db, z, "Firma A")
        self.assertEqual(self.rekordy("Firma A"), set())

    def test_wznowienie_uzywa_klucza_osoby_wznawiajacej(self):
        z = self.lista("ala", ["1"])
        with mock.patch.object(rdzen, "uruchom") as uruchom:
            rdzen.wznow(self.db, z, "Firma A", "adam")
        uruchom.assert_called_once_with(z)
        self.assertEqual(self.db.execute("SELECT wlasciciel FROM zadania").fetchone()[0], "adam")

    def test_pliki_importu_sa_osobno(self):
        a, b = rdzen.katalog_importow("Firma A"), rdzen.katalog_importow("Firma B")
        self.assertNotEqual(a, b)
        self.assertTrue(a.is_dir() and b.is_dir())

    def test_zmiana_firmy_z_listami_i_bez(self):
        self.lista("ala", ["1", "2"])
        self.lista("adam", ["2"])
        rdzen.ustaw_firme(self.db, "adam", "Firma C")
        self.assertEqual(rdzen.firmy(self.db)["Firma C"], (1, 0))
        rdzen.ustaw_firme(self.db, "ala", "firma c", z_listami=True)
        self.assertEqual(self.rekordy("Firma C"), {"1", "2"})
        self.assertEqual(self.rekordy("Firma A"), {"2"})  # na liście, która została

    def test_usuniecie_list_firmy_nie_rusza_innych(self):
        self.lista("ala", ["1"])
        self.lista("bartek", ["1"])
        (rdzen.katalog_importow("Firma A") / "targi.csv").write_text("x")
        self.assertEqual(rdzen.usun_listy_firmy(self.db, "Firma A"), 1)
        self.assertEqual((self.rekordy("Firma A"), self.rekordy("Firma B")), (set(), {"1"}))
        self.assertEqual(list(rdzen.katalog_importow("Firma A").iterdir()), [])

    def test_usunieta_lista_konczy_pobieranie_i_nie_oddaje_numeru(self):
        zrodlo = mock.Mock(klucze=[], policz=lambda p, k: 3)
        z = rdzen.nowe_zadanie(self.db, "usuwana", "udawane", {}, 0, wlasciciel="ala")

        def pobierz(p, klucze, stan, informuj):
            yield {"zrodlo": "udawane", "id_zrodla": "1", "nazwa": "pierwsza"}
            rdzen.usun_zadanie(self.db, z, "Firma A")
            self.nowa = rdzen.nowe_zadanie(self.db, "cudza", "udawane", {}, 0, wlasciciel="bartek")
            yield {"zrodlo": "udawane", "id_zrodla": "2", "nazwa": "spóźniona"}

        zrodlo.pobierz = pobierz
        with mock.patch.dict(ZRODLA, {"udawane": zrodlo}):
            rdzen.uruchom(z)
            rdzen._watki[z].join(20)
        self.assertGreater(self.nowa, z)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM rekordy").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM zadania_rekordy").fetchone()[0], 0)
        self.assertFalse((rdzen.DANE / "bledy.log").exists())


class StaraBaza(ZBaza):
    """Baza sprzed rozdzielenia firm: wspólny rekord na listach dwóch kont."""

    def test_przejscie_na_firmy(self):
        rdzen.PLIK_BAZY = Path(self.katalog.name) / "stara.db"  # setUp przywróci poprzednią wartość
        s = sqlite3.connect(rdzen.PLIK_BAZY)
        s.executescript(f"""
            CREATE TABLE rekordy (id INTEGER PRIMARY KEY, zrodlo TEXT NOT NULL, id_zrodla TEXT NOT NULL,
                {", ".join(rdzen._KOLUMNY_REKORDU)}, dodatkowe TEXT, UNIQUE (zrodlo, id_zrodla));
            CREATE TABLE zadania (id INTEGER PRIMARY KEY, nazwa TEXT NOT NULL, zrodlo TEXT NOT NULL,
                parametry TEXT NOT NULL, limit_rek INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'oczekuje', pobrano INTEGER NOT NULL DEFAULT 0, szacunek INTEGER, stan TEXT, komunikat TEXT, utworzono TEXT,
                zakonczono TEXT, pominieto INTEGER NOT NULL DEFAULT 0, wlasciciel TEXT);
            CREATE TABLE konta (login TEXT PRIMARY KEY COLLATE NOCASE, haslo TEXT NOT NULL,
                rola TEXT NOT NULL DEFAULT 'user', musi_zmienic INTEGER NOT NULL DEFAULT 1,
                zablokowane INTEGER NOT NULL DEFAULT 0, nieudane INTEGER NOT NULL DEFAULT 0, blokada_do REAL,
                utworzono TEXT, ostatnie_logowanie TEXT, email TEXT);
            CREATE TABLE zadania_rekordy (zadanie_id INTEGER NOT NULL, rekord_id INTEGER NOT NULL,
                PRIMARY KEY (zadanie_id, rekord_id));
            INSERT INTO konta (login, haslo) VALUES ('ala', 'x'), ('bartek', 'x');
            INSERT INTO zadania (id, nazwa, zrodlo, parametry, wlasciciel)
                VALUES (1, 'a', 'plik', '{{}}', 'ala'), (2, 'b', 'plik', '{{}}', 'bartek'),
                       (7, 'c', 'plik', '{{}}', NULL);
            INSERT INTO rekordy (id, zrodlo, id_zrodla, nazwa)
                VALUES (1, 'plik', '1', 'A'), (2, 'plik', '2', 'AB'), (3, 'plik', '3', 'C');
            INSERT INTO zadania_rekordy VALUES (1, 1), (1, 2), (2, 2), (7, 3);""")
        s.close()
        for _ in range(2):  # drugie otwarcie niczego już nie zmienia
            db = rdzen.polacz()
            wynik = [tuple(r) for r in db.execute(
                "SELECT z.id, z.firma, r.firma, r.nazwa FROM zadania z JOIN zadania_rekordy zr ON zr.zadanie_id = z.id "
                "JOIN rekordy r ON r.id = zr.rekord_id ORDER BY z.id, r.nazwa")]
            self.assertEqual(wynik, [(1, "ala", "ala", "A"), (1, "ala", "ala", "AB"), (2, "bartek", "bartek", "AB"),
                                     (7, "", "", "C")])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM rekordy").fetchone()[0], 4)
            tabele = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name LIKE '%_stare'")}
            self.assertEqual(tabele, set())
            db.close()
        db = rdzen.polacz()
        self.assertEqual(rdzen.nowe_zadanie(db, "nowa", "plik", {}, 0, wlasciciel="ala"), 8)
        db.close()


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
