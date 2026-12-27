"""Zarządzanie kontami programu - tylko z serwera (w programie nie ma rejestracji).

Na serwerze (polecenie: wdrozenie/baza-klientow-konta):
    sudo baza-klientow-konta lista
    sudo baza-klientow-konta dodaj LOGIN --firma "NAZWA"   # wypisuje hasło startowe, do zmiany przy 1. logowaniu
    sudo baza-klientow-konta firma LOGIN "NAZWA"     # przenosi konto do firmy (--z-listami: razem z jego listami)
    sudo baza-klientow-konta usun-listy "NAZWA"      # usuwa wszystkie listy firmy, np. po końcu umowy
    sudo baza-klientow-konta haslo LOGIN             # nowe hasło startowe (np. gdy ktoś zapomniał)
    sudo baza-klientow-konta odblokuj LOGIN          # zdejmuje blokadę (ręczną i po nieudanych próbach)
    sudo baza-klientow-konta usun LOGIN              # usuwa konto i jego klucze API
    sudo baza-klientow-konta email LOGIN ADRES       # adres do resetu hasła mailem ("" = usuń)

Konta z tą samą firmą widzą te same listy. Opcja --admin przy „dodaj” daje dostęp do kont wszystkich firm,
więc jest tylko dla właściciela serwera, nie dla klientów.
"""
import argparse
import sys
import time

import rdzen


def opis_firmy(db, firma: str) -> str:
    kont, list_ = rdzen.firmy(db).get(firma, (0, 0))
    return f"firma „{firma}” (kont: {kont}, list: {list_})"


def main():
    p = argparse.ArgumentParser(description="Konta programu Baza klientów B2B")
    pod = p.add_subparsers(dest="polecenie", required=True)
    pod.add_parser("lista")
    d = pod.add_parser("dodaj")
    d.add_argument("login")
    d.add_argument("--firma", required=True, help="konta z tą samą firmą widzą te same listy")
    d.add_argument("--admin", action="store_true", help="rola Administrator: zarządza kontami wszystkich firm")
    f = pod.add_parser("firma")
    f.add_argument("login")
    f.add_argument("nazwa")
    f.add_argument("--z-listami", action="store_true", help="przenieś też listy uruchomione przez to konto")
    u = pod.add_parser("usun-listy")
    u.add_argument("nazwa")
    u.add_argument("--tak", action="store_true", help="usuń bez możliwości cofnięcia (bez tego tylko pokazuje ile)")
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
            print(f"{k['login']:<20} {k['firma']:<25} {rdzen.ROLE[k['rola']]:<15} {stan:<20} "
                  f"{k['email'] or '(brak e-mail)':<30} ostatnie logowanie: {k['ostatnie_logowanie'] or '-'}")
        for nazwa, (kont, list_) in rdzen.firmy(db).items():
            if not kont:
                print(f"Bez kont: {'listy bez firmy' if not nazwa else f'firma „{nazwa}”'}, list: {list_}")
        return

    if a.polecenie == "usun-listy":
        firma = rdzen.nazwa_firmy(db, a.nazwa) if a.nazwa.strip() else ""  # "" = listy bez firmy
        if firma not in rdzen.firmy(db):
            sys.exit(f"Nie ma firmy „{a.nazwa}”.")
        if a.tak:
            print(f"Usunięto list: {rdzen.usun_listy_firmy(db, firma)}, {opis_firmy(db, firma)}.")
        else:
            print(f"Do usunięcia: {opis_firmy(db, firma)}. Konta zostaną. Aby usunąć listy, dodaj --tak.")
        return

    if a.polecenie != "dodaj" and not rdzen.konto(db, a.login):
        sys.exit(f"Nie ma konta {a.login}.")
    if a.polecenie == "dodaj":
        try:
            haslo = rdzen.dodaj_konto(db, a.login, "admin" if a.admin else "user", firma=a.firma)
        except ValueError as e:
            sys.exit(str(e))
        print(f"Konto {a.login}: {opis_firmy(db, rdzen.konto(db, a.login)['firma'])}.")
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
    elif a.polecenie == "firma":
        try:
            firma = rdzen.ustaw_firme(db, a.login, a.nazwa, a.z_listami)
        except ValueError as e:
            sys.exit(str(e))
        print(f"Konto {a.login}: {opis_firmy(db, firma)}.")
    elif a.polecenie == "usun":
        firma = rdzen.konto(db, a.login)["firma"]
        rdzen.usun_konto(db, a.login)
        print(f"Konto {a.login} usunięte razem z jego kluczami API.")
        kont, list_ = rdzen.firmy(db).get(firma, (0, 0))
        if list_ and not kont:
            print(f"Firma „{firma}” nie ma już kont, a zostały jej listy ({list_}). "
                  f"Usuniesz je poleceniem: usun-listy \"{firma}\" --tak")


if __name__ == "__main__":
    main()
