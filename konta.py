"""Zarządzanie kontami programu - tylko z serwera (w programie nie ma rejestracji).

Na serwerze (polecenie: wdrozenie/baza-klientow-konta):
    sudo baza-klientow-konta lista
    sudo baza-klientow-konta dodaj LOGIN [--admin]   # wypisuje hasło startowe, do zmiany przy 1. logowaniu
    sudo baza-klientow-konta haslo LOGIN             # nowe hasło startowe (np. gdy ktoś zapomniał)
    sudo baza-klientow-konta odblokuj LOGIN          # zdejmuje blokadę (ręczną i po nieudanych próbach)
    sudo baza-klientow-konta usun LOGIN              # usuwa konto i jego klucze API
    sudo baza-klientow-konta email LOGIN ADRES       # adres do resetu hasła mailem ("" = usuń)
"""
import argparse
import sys
import time

import rdzen


def main():
    p = argparse.ArgumentParser(description="Konta programu Baza klientów B2B")
    pod = p.add_subparsers(dest="polecenie", required=True)
    pod.add_parser("lista")
    d = pod.add_parser("dodaj")
    d.add_argument("login")
    d.add_argument("--admin", action="store_true", help="rola Administrator (domyślnie Użytkownik)")
    for nazwa in ("haslo", "odblokuj", "usun"):
        pod.add_parser(nazwa).add_argument("login")
    e = pod.add_parser("email")
    e.add_argument("login")
    e.add_argument("adres", help='adres e-mail ("" usuwa)')
    a = p.parse_args()

    db = rdzen.polacz()
    if a.polecenie == "lista":
        konta = db.execute("SELECT * FROM konta ORDER BY login").fetchall()
        if not konta:
            print("Brak kont.")
        for k in konta:
            stan = "zablokowane" if k["zablokowane"] else (
                "czasowo zablokowane" if (k["blokada_do"] or 0) > time.time() else "aktywne")
            print(f"{k['login']:<20} {rdzen.ROLE[k['rola']]:<15} {stan:<20} {k['email'] or '(brak e-mail)':<30} "
                  f"ostatnie logowanie: {k['ostatnie_logowanie'] or '-'}")
        return

    if a.polecenie != "dodaj" and not rdzen.konto(db, a.login):
        sys.exit(f"Nie ma konta {a.login}.")
    if a.polecenie == "dodaj":
        try:
            haslo = rdzen.dodaj_konto(db, a.login, "admin" if a.admin else "user")
        except ValueError as e:
            sys.exit(str(e))
        print(f"Konto {a.login} założone. Hasło startowe (do zmiany przy pierwszym logowaniu): {haslo}")
    elif a.polecenie == "haslo":
        haslo = rdzen.losowe_haslo()
        rdzen.ustaw_haslo(db, a.login, haslo, musi_zmienic=True)
        print(f"Nowe hasło startowe konta {a.login} (do zmiany przy logowaniu): {haslo}")
    elif a.polecenie == "odblokuj":
        db.execute("UPDATE konta SET zablokowane = 0, nieudane = 0, blokada_do = NULL WHERE login = ?", (a.login,))
        db.commit()
        print(f"Konto {a.login} odblokowane.")
    elif a.polecenie == "email":
        if blad := rdzen.ustaw_email(db, a.login, a.adres):
            sys.exit(blad)
        print(f"E-mail konta {a.login}: {a.adres.strip() or '(usunięty)'}")
    elif a.polecenie == "usun":
        rdzen.usun_konto(db, a.login)
        print(f"Konto {a.login} usunięte razem z jego kluczami API.")


if __name__ == "__main__":
    main()
