"""Wstęga autora i licencja programu.

Bez licencji wstęga zajmuje pół ekranu na każdej stronie. Licencja to jeden wiersz tekstu podpisany kluczem
autora (Ed25519), zapisany w pliku dane/licencja.txt. Inne miejsce wskazuje zmienna BAZA_KLIENTOW_LICENCJA.

Usuwanie, zasłanianie lub obchodzenie wstęgi bez licencji narusza punkt 4 pliku LICENSE.
"""
import base64
import binascii
import hashlib
import json
import os
from datetime import date
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

KATALOG = Path(__file__).resolve().parent
GRAFIKA = KATALOG / "grafika" / "wstega.webp"
SKROT_GRAFIKI = "0bfa31c5ab8786bffba9d471da47fe827f9e3410d9bee336b13e2f4c8c2ba5fe"
KLUCZ_PUBLICZNY = "CEpDS/cW/6u6M8CckumzuA3BjKP+hAwyy4risndqz7g="
PLIK = Path(os.environ.get("BAZA_KLIENTOW_LICENCJA") or
            Path(os.environ.get("BAZA_KLIENTOW_DANE", KATALOG / "dane")) / "licencja.txt")

# Rozmiar wstęgi: bez licencji pół ekranu, z licencją róg albo wcale (pole "wstega" w licencji).
ROZMIARY = {"pol_ekranu": "max(50vw, min(100vw, 50vh))", "rog": "clamp(130px, 15vw, 210px)", "brak": None}


class BladLicencji(Exception):
    """Nie ma licencji, a wstęga jest usunięta lub zmieniona."""


def odczytaj(tekst: str) -> dict | None:
    """Treść licencji, jeśli podpis się zgadza i licencja nie wygasła. W innym razie None."""
    try:
        tresc, podpis = (base64.urlsafe_b64decode(c + "=" * (-len(c) % 4)) for c in tekst.strip().split("."))
        Ed25519PublicKey.from_public_bytes(base64.b64decode(KLUCZ_PUBLICZNY)).verify(podpis, tresc)
        lic = json.loads(tresc)
        if lic.get("program") != "baza-klientow-ceidg" or lic.get("wstega") not in ROZMIARY:
            return None
        if lic.get("wazna_do") and date.fromisoformat(lic["wazna_do"]) < date.today():
            return None
        return lic
    except (ValueError, binascii.Error, InvalidSignature, AttributeError, TypeError):
        return None


def wczytaj() -> dict | None:
    try:
        return odczytaj(PLIK.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def rozmiar() -> str:
    lic = wczytaj()
    return lic["wstega"] if lic else "pol_ekranu"


def grafika() -> bytes:
    """Plik wstęgi. Gdy go brakuje albo jest podmieniony, program się nie uruchomi."""
    try:
        dane = GRAFIKA.read_bytes()
    except OSError:
        dane = b""
    if hashlib.sha256(dane).hexdigest() != SKROT_GRAFIKI:
        raise BladLicencji("Brakuje oryginalnej wstęgi autora (grafika/wstega.webp). Przywróć ten plik "
                           "albo dodaj licencję. Szczegóły są w pliku LICENSE.")
    return dane


def sprawdz() -> None:
    """Wywoływane przy każdym połączeniu z bazą (rdzen.polacz)."""
    if ROZMIARY[rozmiar()]:
        grafika()


def styl() -> str:
    """CSS wstęgi w lewym dolnym rogu, nad całą stroną. Kliknięcia przechodzą przez nią do programu."""
    bok = ROZMIARY[rozmiar()]
    if not bok:
        return ""
    obraz = base64.b64encode(grafika()).decode()
    return (f'.stApp::after{{content:"";position:fixed;left:0;bottom:0;width:{bok};height:{bok};'
            f'background:url("data:image/webp;base64,{obraz}") left bottom/contain no-repeat;'
            'pointer-events:none;z-index:2147483000}')


def pokaz(st) -> None:
    """Rysuje wstęgę. Musi być pierwszym wywołaniem po st.set_page_config, przed logowaniem."""
    try:
        css = styl()
    except BladLicencji as e:
        st.error(str(e))
        st.stop()
    if css:
        st.html(f"<style>{css}</style>")
