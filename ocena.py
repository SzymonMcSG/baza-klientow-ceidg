"""Ocena, na ile firma faktycznie działa w docelowej branży - na podstawie kodów PKD i nazwy firmy.

Wiele firm wpisuje do rejestru dziesiątki kodów PKD "na zapas", więc sam kod o niczym nie świadczy.
"""
import re

POZIOMY = {
    "A": "A - główna działalność w branży",
    "B": "B - nazwa wskazuje na branżę",
    "C": "C - inna produkcja żywności",
    "D": "D - handel lub gastronomia spożywcza",
    "E": "E - inna branża, profil spożywczy",
    "X1": "X - ponad 30 kodów PKD",
    "X2": "X - profil głównie niespożywczy",
    "X3": "X - brak szczegółów",
}
MAKS_KODOW = 30
MIN_UDZIAL_SPOZYWCZY = 0.3


def kod_spozywczy(k: str) -> bool:
    return k[:2] in ("10", "11", "56") or k[:3] in ("463", "472") or k == "4711Z"


def _poziom(rek: dict, kody: list[str], kody_docelowe: set, slowa: str, pomin) -> str:
    glowny = rek.get("pkd_glowny") or ""
    if not kody and not glowny:
        return "X3"
    if glowny in kody_docelowe:
        return "A"
    nazwa = rek.get("nazwa") or ""
    for czesc in pomin:  # imię i nazwisko właściciela (np. "Piekarski") nie świadczy o branży
        if czesc:
            nazwa = re.sub(re.escape(czesc), "", nazwa, flags=re.I)
    if slowa and re.search(slowa, nazwa, re.I):
        return "B"
    if len(kody) > MAKS_KODOW:
        return "X1"
    if glowny[:2] in ("10", "11"):
        return "C"
    if glowny[:2] == "56" or glowny[:3] in ("463", "472") or glowny in ("4711Z", "4781Z", "4791Z"):
        return "D"
    if sum(map(kod_spozywczy, kody)) / max(len(kody), 1) >= MIN_UDZIAL_SPOZYWCZY:
        return "E"
    return "X2"


def ocen(rek: dict, kody_docelowe: set, slowa: str = "", pomin=()) -> dict:
    """Uzupełnia rekord o pola dopasowanie, kody_branzy i liczba_kodow."""
    kody = [k for k in (rek.get("pkd_wszystkie") or "").split(",") if k]
    rek["kody_branzy"] = ",".join(k for k in kody if k in kody_docelowe)
    rek["liczba_kodow"] = len(kody)
    rek["dopasowanie"] = POZIOMY[_poziom(rek, kody, kody_docelowe, slowa, pomin)]
    return rek
