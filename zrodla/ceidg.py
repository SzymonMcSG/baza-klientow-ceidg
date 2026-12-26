"""CEIDG - Hurtownia Danych (API v3): jednoosobowe działalności gospodarcze i wspólnicy spółek cywilnych.

Ograniczenia API sprawdzone na produkcji (część nie jest opisana w dokumentacji):
- 50 zapytań / 3 min i 1000 / godz.; po przekroczeniu 180 s blokady liczonej od ostatniego zapytania,
- maks. 25 firm na stronę, maks. 5 wartości w parametrze listowym (pkd, wojewodztwo...),
- maks. 5 identyfikatorów w jednym zapytaniu o szczegóły,
- dalekie strony wyników odpowiadają bardzo wolno, więc lista jest dzielona na zakresy dat rozpoczęcia.
"""
import re
import threading
import time
from datetime import date, timedelta

import requests

from ocena import ocen
from rdzen import BladKlucza, Klucz, Parametr, Zrodlo

API = "https://dane.biznes.gov.pl/api/ceidg/v3"
ODSTEP_S = 3.7
PAUZA_429_S = 185
TIMEOUT_S = 180
MAKS_PONOWIEN = 10
LIMIT_STRONY = 25
MAKS_LISTA = 5
MAKS_IDS = 5
PROG_PODZIALU = 250

_SLOWA_PIECZYWO = (r"piekar|pieka|cukierni|ciast|wypiek|chleb|pączk|\btort|bułk|bułecz|bakery|\bbake|pastry"
                   r"|patisserie|\bcake|słodk|łakoc|rogal|bagiet|croissant|gofr|piernik")
# Branża -> (kody PKD bez kropek, słowa w nazwie firmy wskazujące na branżę)
BRANZE = {
    "Pieczywo i ciastka": (["1071Z", "1072Z"], _SLOWA_PIECZYWO),
    "Lody": (["1052Z"], r"\blod|lodziar|gelat"),
    "Napoje": (["1107Z"], r"napoj|napój|\bsok|tłocz|browar|drink|beverage"),
    "Słodycze i czekolada": (["1082Z"], r"cukierk|czekolad|słodycz|słodk|łakoc|praline|chocolate|\bcandy"),
    "Suplementy i żywność dietetyczna": (["1089Z", "1086Z"], r"suplement|witamin|\bdiet|nutri|\bzioł|\bherb"),
    "Półprodukty spożywcze": (["1061Z", "1062Z", "1039Z", "1041Z", "1042Z", "1081Z", "1084Z", "1089Z"],
                              r"półprodukt|polprodukt|\bmąk|młyn|zakwas|drożdż|bakali|koncentrat|przypraw"
                              r"|mieszank|dodatki do|\bmargaryn"),
    "Hurtownie spożywcze": (["4634B", "4636Z", "4637Z", "4638Z", "4639Z"], r"hurt|dystryb|wholesale|\bgastro"),
}
WOJEWODZTWA = ["dolnośląskie", "kujawsko-pomorskie", "lubelskie", "lubuskie", "łódzkie", "małopolskie",
               "mazowieckie", "opolskie", "podkarpackie", "podlaskie", "pomorskie", "śląskie",
               "świętokrzyskie", "warmińsko-mazurskie", "wielkopolskie", "zachodniopomorskie"]
STATUSY = ["AKTYWNY", "ZAWIESZONY", "OCZEKUJE_NA_ROZPOCZECIE_DZIALANOSCI", "WYKRESLONY"]

# Jeden wspólny limit zapytań dla wszystkich zadań CEIDG działających naraz.
_blokada = threading.Lock()
_ostatnie = 0.0


class _Klient:
    def __init__(self, token: str | None, informuj):
        if not token:
            raise BladKlucza("brak tokenu CEIDG - dodaj go w zakładce Klucze API")
        self.sesja = requests.Session()
        self.sesja.headers["Authorization"] = f"Bearer {token}"
        self.informuj = informuj

    def get(self, url: str, params=None):
        global _ostatnie
        with _blokada:
            bledy = 0
            while True:
                czekaj = ODSTEP_S - (time.monotonic() - _ostatnie)
                if czekaj > 0:
                    time.sleep(czekaj)
                try:
                    r = self.sesja.get(url, params=params, timeout=TIMEOUT_S)
                except requests.RequestException as e:
                    _ostatnie = time.monotonic()
                    bledy = self._ponow(bledy, f"błąd połączenia ({e.__class__.__name__})")
                    continue
                _ostatnie = time.monotonic()

                if r.status_code == 429:
                    self.informuj(f"Limit zapytań CEIDG - przerwa {PAUZA_429_S} s")
                    time.sleep(PAUZA_429_S)
                    _ostatnie = time.monotonic()
                    continue
                if r.status_code >= 500:
                    bledy = self._ponow(bledy, f"błąd serwera {r.status_code}")
                    continue
                if r.status_code in (401, 403):
                    raise BladKlucza(f"CEIDG odrzuciło token ({r.status_code}) - sprawdź go w zakładce Klucze API")
                if r.status_code == 204:
                    return None
                if r.status_code == 400:
                    raise RuntimeError(f"CEIDG odrzuciło zapytanie: {r.text[:300]}")
                r.raise_for_status()
                try:
                    return r.json()
                except ValueError:
                    bledy = self._ponow(bledy, "niepełna odpowiedź serwera")

    def _ponow(self, bledy: int, opis: str) -> int:
        bledy += 1
        if bledy > MAKS_PONOWIEN:
            raise RuntimeError(f"CEIDG nie odpowiada poprawnie ({opis}). Spróbuj później - kliknij Wznów.")
        pauza = min(30 * bledy, 300)
        self.informuj(f"{opis}, ponawiam za {pauza} s ({bledy}/{MAKS_PONOWIEN})")
        time.sleep(pauza)
        return bledy


def _paczki(lista, n):
    return [lista[i:i + n] for i in range(0, len(lista), n)] or [[]]


def _kod(pozycja) -> str:
    return ((pozycja or {}).get("kod") or (pozycja or {}).get("symbol") or "").replace(".", "")


class Ceidg(Zrodlo):
    id = "ceidg"
    nazwa = "CEIDG - jednoosobowe działalności"
    opis = ("Publiczny rejestr przedsiębiorców (bez spółek z KRS). Wyszukiwanie po kodach PKD i województwach; "
            "kontakt (e-mail, telefon, WWW) tylko jeśli przedsiębiorca sam go podał. Darmowe, ale wolne: "
            "ok. 4 tys. firm na godzinę.")
    klucze = [Klucz("token", "Token API Hurtowni Danych CEIDG",
                    "Wniosek o dostęp: dane.biznes.gov.pl (logowanie Profilem Zaufanym). "
                    "Token przychodzi mailem po nadaniu uprawnień.")]
    parametry = [
        Parametr("branze", "Branże (gotowe zestawy kodów PKD)", "wielokrotny", list(BRANZE), [],
                 pomoc="Wybierz co najmniej jedną branżę albo wpisz kody PKD poniżej"),
        Parametr("pkd_dodatkowe", "Dodatkowe kody PKD", "tekst", domyslna="",
                 pomoc="Oddzielone przecinkami, np. 10.73.Z, 1085Z"),
        Parametr("wojewodztwa", "Województwa", "wielokrotny", WOJEWODZTWA, [],
                 pomoc="Puste = cała Polska"),
        Parametr("statusy", "Status działalności", "wielokrotny", STATUSY, [],
                 pomoc="Puste = tylko aktywne firmy"),
        Parametr("slowa", "Dodatkowe słowa w nazwie firmy (do oceny dopasowania)", "tekst", domyslna="",
                 pomoc="Oddzielone przecinkami, np. pierogi, catering"),
    ]

    # ---- parametry -> zapytania

    def _kody(self, p) -> list[str]:
        kody = [k for b in p.get("branze") or [] for k in BRANZE[b][0]]
        for k in re.split(r"[,;\s]+", p.get("pkd_dodatkowe") or ""):
            k = k.replace(".", "").upper()
            if re.fullmatch(r"\d{4}[A-Z]", k):
                kody.append(k)
        return list(dict.fromkeys(kody))

    def _slowa(self, p) -> str:
        czesci = [BRANZE[b][1] for b in p.get("branze") or []]
        czesci += [re.escape(s.strip()) for s in (p.get("slowa") or "").split(",") if s.strip()]
        return "|".join(czesci)

    def _zapytania(self, p):
        """Lista zapytań bazowych - API przyjmuje maks. 5 wartości w parametrze listowym."""
        kody = self._kody(p)
        if not kody:
            raise ValueError("Wybierz branżę albo wpisz kody PKD.")
        statusy = p.get("statusy") or ["AKTYWNY"]
        for kody_czesc in _paczki(kody, MAKS_LISTA):
            for woj_czesc in _paczki(p.get("wojewodztwa") or [], MAKS_LISTA):
                baza = [("pkd", k) for k in kody_czesc] + [("wojewodztwo", w) for w in woj_czesc]
                baza += [("status", s) for s in statusy] + [("limit", LIMIT_STRONY)]
                yield baza, f"{','.join(kody_czesc)}|{','.join(woj_czesc)}|{','.join(statusy)}"

    # ---- interfejs źródła

    def test_kluczy(self, klucze):
        _Klient(klucze.get("token"), lambda _: None).get(f"{API}/firmy", [("pkd", "1071Z"), ("limit", 1)])
        return "Token działa."

    def policz(self, p, klucze):
        kl = _Klient(klucze.get("token"), lambda _: None)
        # Firmy z kilkoma kodami liczą się w każdej paczce kodów - to górny szacunek.
        return sum(((kl.get(f"{API}/firmy", baza[:-1] + [("limit", 1)]) or {}).get("count") or 0)
                   for baza, _ in self._zapytania(p))

    def szacuj_czas(self, liczba):
        return liczba * (1 / LIMIT_STRONY + 1 / MAKS_IDS) * ODSTEP_S

    def podglad(self, p, klucze, n):
        kl = _Klient(klucze.get("token"), lambda _: None)
        baza, _ = next(iter(self._zapytania(p)))
        dane = kl.get(f"{API}/firmy", baza[:-1] + [("limit", min(max(n, 1), LIMIT_STRONY))])
        wpisy = ((dane or {}).get("firmy") or [])[:n]
        return list(self._szczegoly(kl, wpisy, set(self._kody(p)), self._slowa(p)))

    def pobierz(self, p, klucze, stan, informuj):
        kl = _Klient(klucze.get("token"), informuj)
        kody, slowa = set(self._kody(p)), self._slowa(p)
        widziane = set()
        for strona in self._strony(kl, p, stan, informuj):
            nowe = [w for w in strona if w["id"].upper() not in widziane]
            widziane.update(w["id"].upper() for w in nowe)
            yield from self._szczegoly(kl, nowe, kody, slowa)

    # ---- pobieranie

    def _strony(self, kl, p, stan, informuj):
        """Strony listy firm. Gotowe zakresy dat trafiają do stanu, więc wznowienie je pomija."""
        koniec = date.fromisoformat(stan.setdefault("do", date.today().isoformat()))
        gotowe = stan.setdefault("gotowe", [])
        for baza, opis in self._zapytania(p):
            zakresy = [(date(1900, 1, 1), koniec)]
            while zakresy:
                od, do = zakresy.pop()
                klucz = f"{opis}|{od}|{do}"
                if klucz in gotowe:
                    continue
                dane = kl.get(f"{API}/firmy", baza + [("dataod", od.isoformat()), ("datado", do.isoformat())])
                ile = (dane or {}).get("count") or 0
                if ile > PROG_PODZIALU and od < do:
                    srodek = od + (do - od) // 2
                    zakresy += [(od, srodek), (srodek + timedelta(days=1), do)]
                    continue
                if ile:
                    informuj(f"Pobieram firmy rozpoczęte {od} .. {do} ({ile})")
                odwiedzone = set()
                while (dane or {}).get("firmy"):
                    yield dane["firmy"]
                    linki = dane.get("links") or {}
                    odwiedzone.add(linki.get("self"))
                    nastepna = linki.get("next")
                    # Na ostatniej stronie next == self. Token wysyłamy tylko pod adres API.
                    if not nastepna or nastepna in odwiedzone or not nastepna.startswith(API + "/"):
                        break
                    odwiedzone.add(nastepna)
                    dane = kl.get(nastepna)
                gotowe.append(klucz)

    def _szczegoly(self, kl, wpisy, kody, slowa):
        for paczka in _paczki(wpisy, MAKS_IDS):
            if not paczka:
                continue
            dane = kl.get(f"{API}/firma", [("ids", w["id"]) for w in paczka])
            mapa = {f["id"].upper(): f for f in (dane or {}).get("firma") or []}
            for w in paczka:
                yield self._rekord(w, mapa.get(w["id"].upper(), {}), kody, slowa)

    def _rekord(self, w, s, kody, slowa):
        adres = s.get("adresDzialalnosci") or w.get("adresDzialalnosci") or {}
        wl = w.get("wlasciciel") or {}
        glowny = s.get("pkdGlowny") or {}
        ulica = " ".join(filter(None, [adres.get("ulica"), adres.get("budynek")]))
        rek = {
            "zrodlo": self.id,
            "id_zrodla": w["id"].upper(),
            "nazwa": " ".join((w.get("nazwa") or "").split()),
            "nip": wl.get("nip"),
            "regon": wl.get("regon"),
            "osoba": " ".join(filter(None, [wl.get("imie"), wl.get("nazwisko")])),
            "email": s.get("email"),
            "telefon": s.get("telefon"),
            "www": s.get("www"),
            "adres": ulica + (f" lok. {adres['lokal']}" if adres.get("lokal") else ""),
            "kod": adres.get("kod"),
            "miasto": adres.get("miasto"),
            "wojewodztwo": (adres.get("wojewodztwo") or "").upper(),
            "pkd_glowny": _kod(glowny),
            "pkd_glowny_nazwa": glowny.get("nazwa"),
            "pkd_wszystkie": ",".join(filter(None, (_kod(x) for x in s.get("pkd") or []))),
            "status": s.get("status") or w.get("status"),
            "data_rozpoczecia": w.get("dataRozpoczecia"),
            "dodatkowe": {"rok_pkd": s.get("rokPkd"), "link": w.get("link")},
        }
        return ocen(rek, kody, slowa, pomin=[wl.get("imie"), wl.get("nazwisko")])
