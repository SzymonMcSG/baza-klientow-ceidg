"""Import firm z pliku Excel lub CSV - np. list z targów, eksportów z innych baz albo starszego pliku."""
import re
import unicodedata
from pathlib import Path

import pandas as pd

from rdzen import POLA, Parametr, Zrodlo


def _norm(tekst) -> str:
    tekst = unicodedata.normalize("NFKD", str(tekst)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", tekst)


# Pole -> nagłówki kolumn, które mu odpowiadają (porównywane bez polskich znaków, spacji i wielkości liter).
SYNONIMY = {
    "nazwa": ["nazwa", "nazwa firmy", "firma", "company", "company name", "name"],
    "nip": ["nip", "vat", "vat id", "tax id"],
    "regon": ["regon"],
    "osoba": ["osoba", "osoba kontaktowa", "kontakt", "imie i nazwisko", "contact", "contact name"],
    "_imie": ["imie", "first name"],
    "_nazwisko": ["nazwisko", "last name", "surname"],
    "email": ["email", "e-mail", "mail", "adres email", "adres e-mail"],
    "telefon": ["telefon", "tel", "nr telefonu", "phone", "telephone"],
    "www": ["www", "strona", "strona www", "website", "url", "web"],
    "adres": ["adres", "ulica", "address", "street"],
    "kod": ["kod pocztowy", "kod", "postal code", "zip"],
    "miasto": ["miasto", "miejscowosc", "city"],
    "wojewodztwo": ["wojewodztwo", "region"],
    "pkd_glowny": ["pkd glowny", "pkd"],
    "pkd_glowny_nazwa": ["pkd glowny nazwa"],
    "pkd_wszystkie": ["wszystkie pkd"],
    "kody_branzy": ["kody pkd z branzy"],
    "liczba_kodow": ["liczba kodow pkd"],
    "dopasowanie": ["dopasowanie"],
    "status": ["status"],
    "data_rozpoczecia": ["data rozpoczecia"],
}
_MAPA = {_norm(s): pole for pole, lista in SYNONIMY.items() for s in lista}
_MAPA.update({_norm(etykieta): pole for pole, etykieta in POLA.items() if pole not in ("zrodlo", "data_pobrania")})


class Plik(Zrodlo):
    id = "plik"
    nazwa = "Import z pliku Excel / CSV"
    opis = ("Wczytuje firmy z własnego pliku. Kolumny są rozpoznawane po nagłówkach (Nazwa, NIP, E-mail, "
            "Telefon, WWW, Miasto...); pozostałe kolumny trafiają do pola 'dodatkowe'. Ponowny import tego "
            "samego pliku aktualizuje rekordy zamiast je dublować.")
    parametry = [
        Parametr("plik", "Plik (.xlsx, .xls, .csv)", "plik"),
        Parametr("wszystkie_arkusze", "Wczytaj wszystkie arkusze Excela", "tak_nie", domyslna=True),
    ]

    def _arkusze(self, p):
        sciezka = Path(p.get("plik") or "")
        if not sciezka.is_file():
            raise ValueError("Wybierz plik do importu.")
        if sciezka.suffix.lower() == ".csv":
            for kodowanie in ("utf-8-sig", "cp1250"):
                try:
                    return {"CSV": pd.read_csv(sciezka, dtype=str, sep=None, engine="python", encoding=kodowanie)}
                except UnicodeDecodeError:
                    continue
            raise ValueError("Nie udało się odczytać kodowania pliku CSV.")
        arkusze = pd.read_excel(sciezka, dtype=str, sheet_name=None if p.get("wszystkie_arkusze") else 0)
        return arkusze if isinstance(arkusze, dict) else {"Arkusz1": arkusze}

    def policz(self, p, klucze):
        return sum(len(df) for df in self._arkusze(p).values())

    def pobierz(self, p, klucze, stan, informuj):
        nazwa_pliku = Path(p["plik"]).name
        for arkusz, df in self._arkusze(p).items():
            kolumny = {k: _MAPA.get(_norm(k)) for k in df.columns}
            informuj(f"Arkusz {arkusz}: {len(df)} wierszy")
            for i, wiersz in enumerate(df.itertuples(index=False)):
                rek = {"zrodlo": self.id, "id_zrodla": f"{nazwa_pliku}|{arkusz}|{i}", "dodatkowe": {}}
                for kolumna, wartosc in zip(df.columns, wiersz):
                    if pd.isna(wartosc) or str(wartosc).strip() == "":
                        continue
                    wartosc = " ".join(str(wartosc).split())
                    pole = kolumny[kolumna]
                    if pole and pole not in rek:
                        rek[pole] = wartosc
                    else:
                        rek["dodatkowe"][str(kolumna)] = wartosc
                imie, nazwisko = rek.pop("_imie", ""), rek.pop("_nazwisko", "")
                if not rek.get("osoba") and (imie or nazwisko):
                    rek["osoba"] = f"{imie} {nazwisko}".strip()
                if rek.get("nazwa") or rek.get("nip") or rek.get("email"):
                    yield rek
