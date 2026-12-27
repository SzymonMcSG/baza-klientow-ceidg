"""Wspólne elementy programu: opis źródła danych, baza SQLite, klucze API i zadania pobierania w tle."""
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterator

import keyring
import keyring.errors

import licencja

KATALOG = Path(__file__).resolve().parent
DANE = Path(os.environ.get("BAZA_KLIENTOW_DANE", KATALOG / "dane"))
DANE.mkdir(parents=True, exist_ok=True)
PLIK_BAZY = DANE / "baza.db"
USLUGA_KLUCZY = "baza-klientow"  # nazwa w Menedżerze poświadczeń Windows

# Ochrona dysku: poniżej tego progu wolnego miejsca (na partycji z danymi) nie da się uruchomić ani wznowić
# pobierania, a trwające pobierania same się wstrzymują. Próg można zmienić zmienną BAZA_KLIENTOW_MIN_WOLNE_MB.
MIN_WOLNE_MB = int(os.environ.get("BAZA_KLIENTOW_MIN_WOLNE_MB", "2048"))
KOMUNIKAT_MIEJSCA = ("Pobranie kolejnej bazy jest niemożliwe z powodu małej ilości miejsca na dysku serwera. "
                     "Skontaktuj się z administracją.")
SPRAWDZAJ_MIEJSCE_CO_S = 30


def wolne_miejsce_mb() -> int:
    return shutil.disk_usage(DANE).free // (1024 * 1024)


def malo_miejsca() -> bool:
    try:
        return wolne_miejsce_mb() < MIN_WOLNE_MB
    except OSError:
        return False  # nie da się sprawdzić - nie blokuj pracy

# Wspólny format rekordu: pole -> etykieta w tabeli i w Excelu.
# Pola, których źródło nie zna, zostają puste; wszystko spoza listy trafia do "dodatkowe".
POLA = {
    "dopasowanie": "Dopasowanie",
    "nazwa": "Nazwa firmy",
    "nip": "NIP",
    "regon": "REGON",
    "osoba": "Osoba",
    "email": "E-mail",
    "telefon": "Telefon",
    "www": "WWW",
    "adres": "Adres",
    "kod": "Kod pocztowy",
    "miasto": "Miasto",
    "wojewodztwo": "Województwo",
    "pkd_glowny": "PKD główny",
    "pkd_glowny_nazwa": "PKD główny – nazwa",
    "kody_branzy": "Kody PKD z branży",
    "liczba_kodow": "Liczba kodów PKD",
    "pkd_wszystkie": "Wszystkie PKD",
    "status": "Status",
    "data_rozpoczecia": "Data rozpoczęcia",
    "zrodlo": "Źródło",
    "data_pobrania": "Data pobrania",
}


# ---------------------------------------------------------------- opis źródła danych

@dataclass
class Klucz:
    nazwa: str
    etykieta: str
    pomoc: str = ""


@dataclass
class Parametr:
    nazwa: str
    etykieta: str
    typ: str  # "tekst" | "liczba" | "wybor" | "wielokrotny" | "tak_nie" | "plik"
    opcje: list = field(default_factory=list)
    domyslna: Any = None
    pomoc: str = ""


class BladKlucza(Exception):
    """Źródło odrzuciło klucz API (brak, nieważny, bez uprawnień)."""


class Zrodlo:
    """Baza danych, z której program umie pobierać firmy. Nowe źródło = nowy plik w katalogu zrodla/.

    Metody dostają `p` (wartości parametrów z formularza) i `klucze` (słownik nazwa -> wartość).
    Każdy rekord to słownik z polami z POLA plus obowiązkowe "id_zrodla" (stałe ID rekordu w źródle,
    po którym program rozpoznaje ten sam rekord przy ponownym pobraniu).
    """
    id = ""
    nazwa = ""
    opis = ""
    klucze: list[Klucz] = []
    parametry: list[Parametr] = []

    def policz(self, p: dict, klucze: dict) -> int | None:
        """Ile rekordów pasuje do parametrów (może być szacunek). None = źródło nie umie policzyć."""
        return None

    def szacuj_czas(self, liczba: int) -> float | None:
        """Szacowany czas pobrania `liczba` rekordów w sekundach. None = brak szacunku."""
        return None

    def podglad(self, p: dict, klucze: dict, n: int) -> list[dict]:
        """Kilka pierwszych rekordów, żeby zobaczyć, jak wyglądają dane."""
        wynik = []
        for rek in self.pobierz(p, klucze, {}, lambda _: None):
            wynik.append(rek)
            if len(wynik) >= n:
                break
        return wynik

    def pobierz(self, p: dict, klucze: dict, stan: dict, informuj: Callable[[str], None]) -> Iterator[dict]:
        """Generator rekordów. `stan` jest zapisywany po każdym rekordzie i wraca przy wznowieniu."""
        raise NotImplementedError

    def test_kluczy(self, klucze: dict) -> str:
        """Sprawdza klucze; zwraca komunikat albo rzuca BladKlucza."""
        return "To źródło nie ma testu kluczy."


# ---------------------------------------------------------------- klucze API

# Na serwerze Linux bez pulpitu nie ma sejfu systemowego - tam klucze trzymamy w pliku
# dostępnym tylko dla użytkownika programu (BAZA_KLIENTOW_KLUCZE=plik).
KLUCZE_W_PLIKU = os.environ.get("BAZA_KLIENTOW_KLUCZE") == "plik"
PLIK_KLUCZY = DANE / "klucze.json"
_blokada_kluczy = threading.Lock()


def _klucze_z_pliku() -> dict:
    return json.loads(PLIK_KLUCZY.read_text(encoding="utf-8")) if PLIK_KLUCZY.exists() else {}


def _zapisz_plik_kluczy(klucze: dict) -> None:
    deskryptor = os.open(PLIK_KLUCZY, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(deskryptor, "w", encoding="utf-8") as f:
        json.dump(klucze, f)


def oczysc_klucz(wartosc: str | None) -> str:
    """Klucz skopiowany z maila bywa połamany na linie albo ma spacje - klucze API ich nie zawierają."""
    return "".join((wartosc or "").split())


def _id_klucza(zrodlo_id: str, nazwa: str, wlasciciel: str | None) -> str:
    # Przy kontach każdy użytkownik ma własne klucze; bez kont (wersja lokalna) - wspólne.
    return f"{wlasciciel.lower()}|{zrodlo_id}:{nazwa}" if wlasciciel else f"{zrodlo_id}:{nazwa}"


def odczytaj_klucz(zrodlo_id: str, nazwa: str, wlasciciel: str | None = None) -> str | None:
    id_ = _id_klucza(zrodlo_id, nazwa, wlasciciel)
    if KLUCZE_W_PLIKU:
        return _klucze_z_pliku().get(id_)
    return keyring.get_password(USLUGA_KLUCZY, id_)


def zapisz_klucz(zrodlo_id: str, nazwa: str, wartosc: str, wlasciciel: str | None = None) -> None:
    id_ = _id_klucza(zrodlo_id, nazwa, wlasciciel)
    if KLUCZE_W_PLIKU:
        with _blokada_kluczy:
            klucze = _klucze_z_pliku()
            klucze[id_] = oczysc_klucz(wartosc)
            _zapisz_plik_kluczy(klucze)
        return
    keyring.set_password(USLUGA_KLUCZY, id_, oczysc_klucz(wartosc))


def usun_klucz(zrodlo_id: str, nazwa: str, wlasciciel: str | None = None) -> None:
    id_ = _id_klucza(zrodlo_id, nazwa, wlasciciel)
    if KLUCZE_W_PLIKU:
        with _blokada_kluczy:
            klucze = _klucze_z_pliku()
            klucze.pop(id_, None)
            _zapisz_plik_kluczy(klucze)
        return
    try:
        keyring.delete_password(USLUGA_KLUCZY, id_)
    except keyring.errors.PasswordDeleteError:
        pass


def usun_klucze_konta(wlasciciel: str) -> None:
    if KLUCZE_W_PLIKU:
        with _blokada_kluczy:
            klucze = _klucze_z_pliku()
            _zapisz_plik_kluczy({k: v for k, v in klucze.items() if not k.startswith(f"{wlasciciel.lower()}|")})


def klucze_zrodla(zrodlo: Zrodlo, wlasciciel: str | None = None) -> dict:
    return {k.nazwa: odczytaj_klucz(zrodlo.id, k.nazwa, wlasciciel) for k in zrodlo.klucze}


# ---------------------------------------------------------------- konta użytkowników

# Na serwerze dostęp wymaga konta (BAZA_KLIENTOW_KONTA=1). Konta zakłada się tylko poleceniem
# na serwerze (konta.py) - w programie nie ma rejestracji.
KONTA_WYMAGANE = os.environ.get("BAZA_KLIENTOW_KONTA") == "1"
ROLE = {"admin": "Administrator", "user": "Użytkownik"}
MAKS_PROB = 5             # nieudane logowania z rzędu, po których konto jest czasowo blokowane
BLOKADA_S = 15 * 60
MIN_DLUGOSC_HASLA = 10
_PUSTY_SKROT = None       # do wyrównania czasu odpowiedzi przy nieistniejącym loginie


def skrot_hasla(haslo: str) -> str:
    sol = secrets.token_bytes(16)
    skrot = hashlib.scrypt(haslo.encode(), salt=sol, n=2 ** 14, r=8, p=1)
    return f"scrypt$16384$8$1${sol.hex()}${skrot.hex()}"


def haslo_pasuje(haslo: str, zapis: str) -> bool:
    _, n, r, p, sol, skrot = zapis.split("$")
    wynik = hashlib.scrypt(haslo.encode(), salt=bytes.fromhex(sol), n=int(n), r=int(r), p=int(p))
    return secrets.compare_digest(wynik.hex(), skrot)


def losowe_haslo() -> str:
    return secrets.token_urlsafe(12)


def blad_hasla(haslo: str) -> str | None:
    if len(haslo) < MIN_DLUGOSC_HASLA:
        return f"Hasło musi mieć co najmniej {MIN_DLUGOSC_HASLA} znaków."
    return None


def konto(db, login: str):
    return db.execute("SELECT * FROM konta WHERE login = ?", (login,)).fetchone()


def firmy(db) -> dict[str, tuple[int, int]]:
    """Nazwa firmy -> (liczba kont, liczba list). Pusta nazwa to listy sprzed założenia kont."""
    return {f: (kont, list_) for f, kont, list_ in db.execute(
        "SELECT firma, SUM(konto), SUM(1 - konto) FROM (SELECT firma, 1 AS konto FROM konta UNION ALL "
        "SELECT firma, 0 FROM zadania) GROUP BY firma ORDER BY firma")}


def nazwa_firmy(db, tekst: str) -> str:
    """Porządkuje nazwę. Gdy taka firma już jest (bez względu na wielkość liter), zwraca zapis z bazy."""
    nazwa = " ".join(tekst.split())
    if not nazwa:
        raise ValueError("Podaj nazwę firmy.")
    return next((f for f in firmy(db) if f.casefold() == nazwa.casefold()), nazwa)


def osobna_firma(db, login: str) -> str:
    """Wolna nazwa firmy dla konta, które nie ma z nikim dzielić list."""
    zajete = {f.casefold() for f in firmy(db)}
    nazwa, nr = login, 2
    while nazwa.casefold() in zajete:
        nazwa, nr = f"{login} ({nr})", nr + 1
    return nazwa


def dodaj_konto(db, login: str, rola: str = "user", *, firma: str) -> str:
    """Zakłada konto z losowym hasłem startowym (do zmiany przy pierwszym logowaniu) i je zwraca.
    Konta z tą samą firmą widzą te same listy, więc firma jest obowiązkowa."""
    if rola not in ROLE:
        raise ValueError(f"Nieznana rola: {rola}")
    if konto(db, login):
        raise ValueError(f"Konto {login} już istnieje.")
    firma = nazwa_firmy(db, firma)
    haslo = losowe_haslo()
    db.execute("INSERT INTO konta (login, haslo, rola, utworzono, firma) VALUES (?, ?, ?, ?, ?)",
               (login, skrot_hasla(haslo), rola, datetime.now().isoformat(timespec="seconds"), firma))
    db.commit()
    return haslo


def ustaw_haslo(db, login: str, haslo: str, musi_zmienic: bool) -> None:
    db.execute("UPDATE konta SET haslo = ?, musi_zmienic = ?, nieudane = 0, blokada_do = NULL WHERE login = ?",
               (skrot_hasla(haslo), int(musi_zmienic), login))
    db.commit()


def ustaw_firme(db, login: str, firma: str, z_listami: bool = False) -> str:
    """Przenosi konto do firmy (na życzenie razem z listami, które uruchomiło). Zwraca zapisaną nazwę."""
    firma = nazwa_firmy(db, firma)
    if z_listami:
        for z in db.execute("SELECT id FROM zadania WHERE wlasciciel = ? COLLATE NOCASE", (login,)).fetchall():
            _przenies_liste(db, z["id"], firma)
    db.execute("UPDATE konta SET firma = ? WHERE login = ?", (firma, login))
    db.commit()
    return firma


def usun_konto(db, login: str) -> None:
    usun_klucze_konta(login)
    db.execute("DELETE FROM konta WHERE login = ?", (login,))
    db.commit()


def zaloguj(db, login: str, haslo: str) -> tuple[dict | None, str]:
    """Zwraca (konto, "") albo (None, komunikat). Komunikat nie zdradza, czy login istnieje."""
    global _PUSTY_SKROT
    zle = "Nieprawidłowy login lub hasło."
    k = konto(db, login.strip())
    if not k:
        _PUSTY_SKROT = _PUSTY_SKROT or skrot_hasla(losowe_haslo())
        haslo_pasuje(haslo, _PUSTY_SKROT)
        return None, zle
    if k["zablokowane"]:
        return None, "Konto jest zablokowane. Skontaktuj się z administratorem."
    if k["blokada_do"] and k["blokada_do"] > time.time():
        return None, f"Za dużo nieudanych prób. Spróbuj za {int((k['blokada_do'] - time.time()) // 60) + 1} min."
    if not haslo_pasuje(haslo, k["haslo"]):
        nieudane = k["nieudane"] + 1
        if nieudane >= MAKS_PROB:
            db.execute("UPDATE konta SET nieudane = 0, blokada_do = ? WHERE login = ?",
                       (time.time() + BLOKADA_S, k["login"]))
        else:
            db.execute("UPDATE konta SET nieudane = ? WHERE login = ?", (nieudane, k["login"]))
        db.commit()
        return None, zle
    db.execute("UPDATE konta SET nieudane = 0, blokada_do = NULL, ostatnie_logowanie = ? WHERE login = ?",
               (datetime.now().isoformat(timespec="seconds"), k["login"]))
    db.commit()
    return dict(konto(db, k["login"])), ""


# ---------------------------------------------------------------- e-mail i reset hasła
# Reset działa, gdy ustawiony jest serwer SMTP (BAZA_KLIENTOW_SMTP, np. 127.0.0.1:25 - lokalny Postfix)
# i adres programu (BAZA_KLIENTOW_ADRES - link w liście). Bez nich opcja „Nie pamiętam hasła” jest ukryta.
SMTP = os.environ.get("BAZA_KLIENTOW_SMTP", "")
MAIL_OD = os.environ.get("BAZA_KLIENTOW_MAIL_OD", "no-reply@localhost")
ADRES_PROGRAMU = os.environ.get("BAZA_KLIENTOW_ADRES", "").rstrip("/") + "/"
RESET_WAZNY_S = 60 * 60
RESET_LIMIT_NA_GODZINE = 3     # listów z linkiem na jedno konto w ciągu godziny
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def reset_dostepny() -> bool:
    return bool(KONTA_WYMAGANE and SMTP and ADRES_PROGRAMU != "/")


def poprawny_email(email: str) -> bool:
    return bool(_EMAIL.match(email)) and len(email) <= 254


def ustaw_email(db, login: str, email: str) -> str | None:
    """Zapisuje (albo czyści pustym tekstem) e-mail konta. Zwraca komunikat błędu albo None."""
    email = email.strip()
    if email and not poprawny_email(email):
        return "To nie wygląda na poprawny adres e-mail."
    if email and db.execute("SELECT 1 FROM konta WHERE email = ? COLLATE NOCASE AND login <> ?",
                            (email, login)).fetchone():
        return "Ten adres e-mail ma już inne konto."
    db.execute("UPDATE konta SET email = ? WHERE login = ?", (email or None, login))
    db.commit()
    return None


def wyslij_mail(do: str, temat: str, tresc: str) -> None:
    import smtplib
    from email.message import EmailMessage
    from email.utils import formataddr, make_msgid
    m = EmailMessage()
    m["From"] = formataddr(("Baza klientów B2B", MAIL_OD))
    m["To"] = do
    m["Subject"] = temat
    m["Message-ID"] = make_msgid(domain=MAIL_OD.split("@")[-1])
    m.set_content(tresc)
    host, _, port = SMTP.partition(":")
    with smtplib.SMTP(host, int(port or 25), timeout=20) as s:
        s.send_message(m)


def _wyslij_w_tle(do: str, temat: str, tresc: str) -> None:
    """Wysyłka w osobnym wątku - odpowiedź programu nie zdradza (czasem), czy konto istnieje."""
    def praca():
        try:
            wyslij_mail(do, temat, tresc)
        except Exception:
            (DANE / "bledy.log").open("a", encoding="utf-8").write(
                f"--- {datetime.now()} wysyłka e-mail\n{traceback.format_exc()}\n")
    threading.Thread(target=praca, daemon=True).start()


def _skrot_tokenu(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def popros_o_reset(db, login_lub_email: str) -> None:
    """Wysyła link do ustawienia nowego hasła, jeśli konto istnieje, ma e-mail i nie jest zablokowane.
    Zawsze kończy się tak samo - wywołujący pokazuje jeden komunikat niezależnie od wyniku."""
    tekst = login_lub_email.strip()
    if not tekst or not reset_dostepny():
        return
    k = db.execute("SELECT * FROM konta WHERE login = ? OR email = ? COLLATE NOCASE", (tekst, tekst)).fetchone()
    if not k or not k["email"] or k["zablokowane"]:
        return
    teraz = time.time()
    ostatnie = db.execute("SELECT COUNT(*) FROM resety_hasel WHERE login = ? AND utworzono > ?",
                          (k["login"], teraz - 3600)).fetchone()[0]
    if ostatnie >= RESET_LIMIT_NA_GODZINE:
        return
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM resety_hasel WHERE wygasa < ?", (teraz - 86400,))
    db.execute("INSERT INTO resety_hasel (skrot, login, utworzono, wygasa) VALUES (?, ?, ?, ?)",
               (_skrot_tokenu(token), k["login"], teraz, teraz + RESET_WAZNY_S))
    db.commit()
    link = f"{ADRES_PROGRAMU}?reset={token}"
    _wyslij_w_tle(k["email"], "Baza klientów B2B - ustawienie nowego hasła", (
        f"Dzień dobry,\n\nktoś (prawdopodobnie Ty) poprosił o ustawienie nowego hasła do konta „{k['login']}” "
        f"w programie Baza klientów B2B.\n\nAby ustawić nowe hasło, otwórz link (ważny {RESET_WAZNY_S // 60} minut, "
        f"działa tylko raz):\n{link}\n\nJeśli to nie Ty - zignoruj tę wiadomość, Twoje hasło się nie zmieni.\n\n"
        "Wiadomość wysłana automatycznie, nie odpowiadaj na nią."))


def konto_z_tokenu(db, token: str):
    """Konto, do którego prowadzi ważny, niewykorzystany link resetu (albo None)."""
    if not token:
        return None
    r = db.execute("SELECT * FROM resety_hasel WHERE skrot = ?", (_skrot_tokenu(token),)).fetchone()
    if not r or r["uzyty"] or r["wygasa"] < time.time():
        return None
    k = konto(db, r["login"])
    return k if k and not k["zablokowane"] else None


def ustaw_haslo_z_tokenu(db, token: str, haslo: str) -> str | None:
    """Ustawia nowe hasło z linku resetu. Zwraca komunikat błędu albo None. Link działa tylko raz."""
    k = konto_z_tokenu(db, token)
    if not k:
        return "Link jest nieprawidłowy, wygasł albo został już użyty. Poproś o nowy."
    if blad := blad_hasla(haslo):
        return blad
    ustaw_haslo(db, k["login"], haslo, musi_zmienic=False)
    db.execute("UPDATE resety_hasel SET uzyty = 1 WHERE login = ?", (k["login"],))  # unieważnia też inne linki
    db.commit()
    if k["email"]:
        _wyslij_w_tle(k["email"], "Baza klientów B2B - hasło zostało zmienione", (
            f"Dzień dobry,\n\nhasło do konta „{k['login']}” w programie Baza klientów B2B zostało właśnie "
            f"zmienione ({datetime.now():%d.%m.%Y %H:%M}) przez link wysłany na ten adres.\n\n"
            "Jeśli to nie Ty - natychmiast skontaktuj się z administratorem.\n\n"
            "Wiadomość wysłana automatycznie, nie odpowiadaj na nią."))
    return None


# ---------------------------------------------------------------- baza danych

# Firma oddziela klientów: listy i rekordy jednej firmy nie są widoczne dla innych. W wersji lokalnej,
# bez kont, firma jest pusta. Numery list nie wracają do użycia (AUTOINCREMENT), więc pobieranie usuniętej
# listy nie dopisze rekordów do nowej.
_KOLUMNY_REKORDU = [p for p in POLA if p != "zrodlo"]
TABELA_REKORDY = f"""CREATE TABLE IF NOT EXISTS rekordy (
    id INTEGER PRIMARY KEY,
    firma TEXT NOT NULL DEFAULT '',
    zrodlo TEXT NOT NULL,
    id_zrodla TEXT NOT NULL,
    {", ".join(_KOLUMNY_REKORDU)},
    dodatkowe TEXT,
    UNIQUE (zrodlo, id_zrodla, firma)
)"""
TABELA_ZADANIA = """CREATE TABLE IF NOT EXISTS zadania (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    firma TEXT NOT NULL DEFAULT '',
    nazwa TEXT NOT NULL,
    zrodlo TEXT NOT NULL,
    parametry TEXT NOT NULL,
    limit_rek INTEGER NOT NULL DEFAULT 0,      -- 0 = bez limitu
    status TEXT NOT NULL DEFAULT 'oczekuje',   -- oczekuje / trwa / wstrzymane / gotowe / blad
    pobrano INTEGER NOT NULL DEFAULT 0,
    pominieto INTEGER NOT NULL DEFAULT 0,      -- odrzucone przez filtr kontaktów
    szacunek INTEGER,
    stan TEXT,
    komunikat TEXT,
    utworzono TEXT,
    zakonczono TEXT,
    wlasciciel TEXT                            -- konto, które uruchomiło (jego klucze API)
)"""
SCHEMAT = f"""
{TABELA_REKORDY};
{TABELA_ZADANIA};
CREATE TABLE IF NOT EXISTS konta (
    login TEXT PRIMARY KEY COLLATE NOCASE,
    haslo TEXT NOT NULL,
    rola TEXT NOT NULL DEFAULT 'user',
    musi_zmienic INTEGER NOT NULL DEFAULT 1,
    zablokowane INTEGER NOT NULL DEFAULT 0,
    nieudane INTEGER NOT NULL DEFAULT 0,
    blokada_do REAL,
    utworzono TEXT,
    ostatnie_logowanie TEXT,
    email TEXT,
    firma TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS resety_hasel (
    skrot TEXT PRIMARY KEY,                    -- SHA-256 tokenu z linku (sam token jest tylko w e-mailu)
    login TEXT NOT NULL,
    utworzono REAL NOT NULL,
    wygasa REAL NOT NULL,
    uzyty INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS zadania_rekordy (
    zadanie_id INTEGER NOT NULL,
    rekord_id INTEGER NOT NULL,
    PRIMARY KEY (zadanie_id, rekord_id)
);
"""


def _kolumny(db, tabela: str) -> list[str]:
    return [k["name"] for k in db.execute(f"PRAGMA table_info({tabela})")]


def _przebuduj(db, tabela: str, schemat: str) -> None:
    """Zakłada tabelę od nowa według schematu i przepisuje do niej dane (SQLite nie zmienia UNIQUE w miejscu)."""
    stare = _kolumny(db, tabela)
    db.execute(f"ALTER TABLE {tabela} RENAME TO {tabela}_stare")
    db.execute(schemat)
    kolumny = ", ".join(k for k in _kolumny(db, tabela) if k in stare)
    db.execute(f"INSERT INTO {tabela} ({kolumny}) SELECT {kolumny} FROM {tabela}_stare")
    db.execute(f"DROP TABLE {tabela}_stare")


def _dodaj_firmy(db) -> None:
    """Baza ze starszej wersji: każde konto dostaje osobną firmę o nazwie loginu, a listy trafiają do firmy
    konta, które je uruchomiło. Konta jednej firmy łączy potem administrator (konta.py firma)."""
    db.execute("BEGIN IMMEDIATE")
    try:
        if "firma" not in _kolumny(db, "konta"):  # inne połączenie mogło zdążyć pierwsze
            _przebuduj(db, "rekordy", TABELA_REKORDY)
            _przebuduj(db, "zadania", TABELA_ZADANIA)
            db.execute("ALTER TABLE konta ADD COLUMN firma TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE konta SET firma = login")
            for z in db.execute("SELECT z.id, k.firma FROM zadania z "
                                "JOIN konta k ON k.login = z.wlasciciel").fetchall():
                _przenies_liste(db, z["id"], z["firma"])
        db.commit()
    except BaseException:
        db.rollback()
        raise


def polacz() -> sqlite3.Connection:
    licencja.sprawdz()  # bez licencji i bez oryginalnej wstęgi program nie działa
    db = sqlite3.connect(PLIK_BAZY, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMAT)
    kolumny = _kolumny(db, "zadania")  # baza ze starszej wersji
    for kolumna, typ in (("pominieto", "INTEGER NOT NULL DEFAULT 0"), ("wlasciciel", "TEXT")):
        if kolumna not in kolumny:
            db.execute(f"ALTER TABLE zadania ADD COLUMN {kolumna} {typ}")
            db.commit()
    if "email" not in _kolumny(db, "konta"):
        db.execute("ALTER TABLE konta ADD COLUMN email TEXT")
        db.commit()
    if "firma" not in _kolumny(db, "konta"):
        _dodaj_firmy(db)
    return db


# Filtr kontaktów: parametr zadania wspólny dla wszystkich źródeł (źródła go nie widzą).
FILTR_KONTAKTOW = "_tylko_z_kontaktem"
POLA_KONTAKTU = {"email": "E-mail", "telefon": "Telefon", "www": "WWW"}


def ma_kontakt(rek: dict, wymagane: list[str]) -> bool:
    """True, jeśli rekord ma co najmniej jeden z wymaganych kontaktów (pusta lista = bez filtra)."""
    return not wymagane or any(str(rek.get(p) or "").strip() for p in wymagane)


class ListaUsunieta(Exception):
    """Listę usunięto w trakcie pobierania."""


class BrakListy(ValueError):
    """Listy nie ma albo należy do innej firmy (z zewnątrz nie widać, które z dwojga)."""


def zapisz_rekord(db: sqlite3.Connection, rek: dict, zadanie_id: int) -> bool:
    """Dodaje albo aktualizuje rekord w firmie zadania i przypisuje go do zadania. True = nowy w tym zadaniu."""
    rek = dict(rek)
    rek.setdefault("data_pobrania", date.today().isoformat())
    kolumny = ["zrodlo", "id_zrodla"] + [k for k in _KOLUMNY_REKORDU if k in rek] + ["dodatkowe"]
    wartosci = [rek[k] for k in kolumny[:-1]] + [json.dumps(rek.get("dodatkowe") or {}, ensure_ascii=False)]
    aktualizacja = ", ".join(f"{k} = excluded.{k}" for k in kolumny[2:])
    wiersz = db.execute(
        f"INSERT INTO rekordy (firma, {', '.join(kolumny)}) "
        f"SELECT firma, {', '.join('?' * len(kolumny))} FROM zadania WHERE id = ? "
        f"ON CONFLICT (zrodlo, id_zrodla, firma) DO UPDATE SET {aktualizacja} RETURNING id",
        (*wartosci, zadanie_id),
    ).fetchone()
    if not wiersz:
        raise ListaUsunieta
    kursor = db.execute("INSERT OR IGNORE INTO zadania_rekordy VALUES (?, ?)", (zadanie_id, wiersz[0]))
    return kursor.rowcount == 1


def nowe_zadanie(db, nazwa: str, zrodlo_id: str, parametry: dict, limit: int, wlasciciel: str | None = None) -> int:
    """Zakłada listę w firmie konta, które ją uruchamia (bez kont - w firmie pustej)."""
    firma = ""
    if wlasciciel:
        k = konto(db, wlasciciel)
        if not k or not k["firma"]:
            raise ValueError(f"Konto {wlasciciel} nie ma przypisanej firmy.")
        firma = k["firma"]
    kursor = db.execute(
        "INSERT INTO zadania (firma, nazwa, zrodlo, parametry, limit_rek, utworzono, wlasciciel) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (firma, nazwa, zrodlo_id, json.dumps(parametry, ensure_ascii=False), limit,
         datetime.now().isoformat(timespec="seconds"), wlasciciel),
    )
    db.commit()
    return kursor.lastrowid


def katalog_importow(firma: str) -> Path:
    """Osobny katalog na pliki każdej firmy - plik o tej samej nazwie nie podmieni cudzego."""
    katalog = DANE / "importy"
    if firma:
        katalog /= hashlib.sha256(firma.encode()).hexdigest()[:16]
    katalog.mkdir(parents=True, exist_ok=True)
    return katalog


def _sprawdz_liste(db, zadanie_id: int, firma: str) -> None:
    if not db.execute("SELECT 1 FROM zadania WHERE id = ? AND firma = ?", (zadanie_id, firma)).fetchone():
        raise BrakListy("Tej listy już nie ma.")


def _usun_osierocone_rekordy(db) -> None:
    db.execute("DELETE FROM rekordy WHERE id NOT IN (SELECT rekord_id FROM zadania_rekordy)")


def _przenies_liste(db, zadanie_id: int, firma: str) -> None:
    """Przypisuje listę do innej firmy. Rekordy są kopiowane, bo mogą należeć też do list, które zostają."""
    kolumny = ", ".join(k for k in _kolumny(db, "rekordy") if k not in ("id", "firma"))
    db.execute(f"INSERT OR IGNORE INTO rekordy (firma, {kolumny}) SELECT ?, {kolumny} FROM rekordy "
               "WHERE id IN (SELECT rekord_id FROM zadania_rekordy WHERE zadanie_id = ?)", (firma, zadanie_id))
    db.execute("UPDATE zadania_rekordy SET rekord_id = (SELECT nowy.id FROM rekordy stary JOIN rekordy nowy "
               "ON nowy.zrodlo = stary.zrodlo AND nowy.id_zrodla = stary.id_zrodla AND nowy.firma = ? "
               "WHERE stary.id = zadania_rekordy.rekord_id) WHERE zadanie_id = ?", (firma, zadanie_id))
    db.execute("UPDATE zadania SET firma = ? WHERE id = ?", (firma, zadanie_id))
    _usun_osierocone_rekordy(db)


def usun_zadanie(db, zadanie_id: int, firma: str) -> None:
    """Usuwa zadanie firmy i rekordy, które nie należą do żadnego innego jej zadania."""
    _sprawdz_liste(db, zadanie_id, firma)
    zatrzymaj(zadanie_id)
    db.execute("DELETE FROM zadania_rekordy WHERE zadanie_id = ?", (zadanie_id,))
    db.execute("DELETE FROM zadania WHERE id = ?", (zadanie_id,))
    _usun_osierocone_rekordy(db)
    db.commit()


def usun_listy_firmy(db, firma: str) -> int:
    """Usuwa wszystkie listy firmy i jej pliki z importu. Zwraca liczbę usuniętych list."""
    listy = db.execute("SELECT id FROM zadania WHERE firma = ?", (firma,)).fetchall()
    for z in listy:
        usun_zadanie(db, z["id"], firma)
    if firma:
        shutil.rmtree(katalog_importow(firma), ignore_errors=True)
    return len(listy)


# ---------------------------------------------------------------- zadania w tle

_watki: dict[int, threading.Thread] = {}
_stop: dict[int, threading.Event] = {}


def trwa(zadanie_id: int) -> bool:
    w = _watki.get(zadanie_id)
    return bool(w and w.is_alive())


def uruchom(zadanie_id: int) -> None:
    if trwa(zadanie_id):
        return
    _stop[zadanie_id] = threading.Event()
    w = threading.Thread(target=_pracuj, args=(zadanie_id, _stop[zadanie_id]), daemon=True)
    _watki[zadanie_id] = w
    w.start()


def zatrzymaj(zadanie_id: int) -> None:
    if zadanie_id in _stop:
        _stop[zadanie_id].set()


def wstrzymaj(db, zadanie_id: int, firma: str) -> None:
    _sprawdz_liste(db, zadanie_id, firma)
    zatrzymaj(zadanie_id)


def wznow(db, zadanie_id: int, firma: str, wlasciciel: str | None) -> None:
    """Wznawia pobieranie kluczami konta, które klika „Wznów”, a nie tego, które zaczęło."""
    _sprawdz_liste(db, zadanie_id, firma)
    if trwa(zadanie_id):
        return
    db.execute("UPDATE zadania SET wlasciciel = ? WHERE id = ?", (wlasciciel, zadanie_id))
    db.commit()
    uruchom(zadanie_id)


def napraw_przerwane(db) -> None:
    """Po zamknięciu programu zadania 'trwa' nie mają już wątku - oznacz je do wznowienia."""
    for z in db.execute("SELECT id FROM zadania WHERE status = 'trwa'").fetchall():
        if not trwa(z["id"]):
            db.execute("UPDATE zadania SET status = 'wstrzymane', komunikat = 'Przerwane - kliknij Wznów' "
                       "WHERE id = ?", (z["id"],))
    db.commit()


def _pracuj(zadanie_id: int, stop: threading.Event) -> None:
    from zrodla import ZRODLA

    db = polacz()

    def ustaw(**pola) -> bool:
        """Zapisuje stan zadania. False = zadania już nie ma."""
        kursor = db.execute(f"UPDATE zadania SET {', '.join(f'{k} = ?' for k in pola)} WHERE id = ?",
                            (*pola.values(), zadanie_id))
        db.commit()
        return kursor.rowcount == 1

    try:
        z = db.execute("SELECT * FROM zadania WHERE id = ?", (zadanie_id,)).fetchone()
        zrodlo = ZRODLA[z["zrodlo"]]
        parametry = json.loads(z["parametry"])
        stan = json.loads(z["stan"] or "{}")
        klucze = klucze_zrodla(zrodlo, z["wlasciciel"])
        limit = z["limit_rek"]
        pobrano = db.execute("SELECT COUNT(*) FROM zadania_rekordy WHERE zadanie_id = ?",
                             (zadanie_id,)).fetchone()[0]
        pominieto = z["pominieto"]
        wymagane = parametry.pop(FILTR_KONTAKTOW, None) or []
        komunikat_dysku = "Wstrzymane: mało miejsca na dysku serwera - skontaktuj się z administracją"
        if malo_miejsca():
            ustaw(status="wstrzymane", komunikat=komunikat_dysku)
            return
        ustaw(status="trwa", komunikat="", pobrano=pobrano)
        sprawdzono_miejsce = time.monotonic()

        if z["szacunek"] is None and not limit:
            ustaw(komunikat="Liczę rekordy...")
            ustaw(szacunek=zrodlo.policz(parametry, klucze), komunikat="")

        if not (limit and pobrano >= limit):
            for rek in zrodlo.pobierz(parametry, klucze, stan, lambda tekst: ustaw(komunikat=tekst)):
                if ma_kontakt(rek, wymagane):
                    pobrano += zapisz_rekord(db, rek, zadanie_id)
                else:
                    pominieto += 1
                if not ustaw(pobrano=pobrano, pominieto=pominieto, stan=json.dumps(stan, ensure_ascii=False)):
                    raise ListaUsunieta
                if limit and pobrano >= limit:
                    break
                if stop.is_set():
                    ustaw(status="wstrzymane", komunikat="Wstrzymane")
                    return
                if time.monotonic() - sprawdzono_miejsce > SPRAWDZAJ_MIEJSCE_CO_S:
                    sprawdzono_miejsce = time.monotonic()
                    if malo_miejsca():
                        ustaw(status="wstrzymane", komunikat=komunikat_dysku)
                        return
        ustaw(status="gotowe", komunikat="", zakonczono=datetime.now().isoformat(timespec="seconds"))
    except ListaUsunieta:
        db.rollback()
    except BladKlucza as e:
        ustaw(status="blad", komunikat=f"Klucz API: {e}")
    except Exception as e:
        (DANE / "bledy.log").open("a", encoding="utf-8").write(
            f"--- {datetime.now()} zadanie {zadanie_id}\n{traceback.format_exc()}\n")
        ustaw(status="blad", komunikat=f"{e.__class__.__name__}: {e}")
    finally:
        db.close()
