"""WZÓR NOWEGO ŹRÓDŁA DANYCH.

Jak dodać nową bazę:
1. Skopiuj ten plik do zrodla/ pod nazwą bez "_" na początku, np. zrodla/krs.py.
2. Uzupełnij id, nazwa, opis, klucze, parametry i metody poniżej.
3. Uruchom program ponownie - źródło pojawi się na liście, a jego klucze w zakładce Klucze API.

Formularz w programie buduje się sam z listy `parametry`. Rekord to słownik z polami z rdzen.POLA
(nazwa, nip, email, telefon, www, miasto...) plus obowiązkowe "id_zrodla"; inne dane wrzuć do "dodatkowe".
Pliki zaczynające się od "_" (jak ten) program pomija.
"""
import requests

from rdzen import BladKlucza, Klucz, Parametr, Zrodlo


class PrzykladoweZrodlo(Zrodlo):
    id = "przyklad"  # krótkie, unikalne, bez spacji - używane w bazie i przy kluczach
    nazwa = "Przykładowe źródło"
    opis = "Co to za baza, czego w niej szukać, ile kosztuje i jakie ma limity."
    klucze = [Klucz("api_key", "Klucz API", "Skąd go wziąć.")]
    parametry = [
        Parametr("fraza", "Szukana fraza", "tekst", domyslna="piekarnia"),
        Parametr("miasta", "Miasta", "wielokrotny", ["Warszawa", "Kraków"], []),
    ]

    def test_kluczy(self, klucze):
        if not klucze.get("api_key"):
            raise BladKlucza("brak klucza")
        return "Klucz działa."

    def policz(self, p, klucze):
        return None  # jeśli API podaje liczbę wyników - zwróć ją

    def pobierz(self, p, klucze, stan, informuj):
        strona = stan.get("strona", 0)  # stan wraca przy wznowieniu - zapisz w nim, gdzie skończyłeś
        while True:
            r = requests.get("https://api.example.com/szukaj", timeout=60,
                             params={"q": p["fraza"], "page": strona, "key": klucze["api_key"]})
            if r.status_code in (401, 403):
                raise BladKlucza("klucz odrzucony")
            r.raise_for_status()
            wyniki = r.json().get("wyniki") or []
            if not wyniki:
                return
            for w in wyniki:
                yield {"zrodlo": self.id, "id_zrodla": str(w["id"]), "nazwa": w.get("nazwa"),
                       "email": w.get("email"), "www": w.get("strona"), "dodatkowe": {"ocena": w.get("ocena")}}
            strona += 1
            stan["strona"] = strona
            informuj(f"Strona {strona}")
