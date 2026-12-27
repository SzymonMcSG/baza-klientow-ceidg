"""Baza klientów B2B - pobieranie firm z różnych źródeł, przegląd, filtrowanie i eksport.

Uruchomienie: python -m streamlit run app.py
"""
import hmac
import io
import json
import os
import time
from datetime import date

# Certyfikaty HTTPS sprawdzane przez magazyn systemu (Windows/Linux), a nie tylko przez wbudowaną listę.
# Potrzebne na komputerach, gdzie antywirus lub proxy firmowe podmienia certyfikaty. Weryfikacja zostaje włączona.
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import pandas as pd
import streamlit as st

import licencja
import rdzen
from rdzen import POLA, BladKlucza
from zrodla import BLEDY, ZRODLA

st.set_page_config(page_title="Baza klientów B2B", page_icon="🗂️", layout="wide")
licencja.pokaz(st)  # wstęga autora, także na stronie logowania

# Na serwerze program jest chroniony hasłem (zmienna BAZA_KLIENTOW_HASLO); lokalnie hasło nie jest ustawione.
HASLO = os.environ.get("BAZA_KLIENTOW_HASLO")
if HASLO and not st.session_state.get("zalogowany"):
    st.title("Baza klientów B2B")
    with st.form("logowanie"):
        podane = st.text_input("Hasło", type="password")
        if st.form_submit_button("Zaloguj"):
            if hmac.compare_digest(podane.encode(), HASLO.encode()):
                st.session_state["zalogowany"] = True
                st.rerun()
            time.sleep(2)  # spowalnia zgadywanie hasła
            st.error("Nieprawidłowe hasło.")
    st.stop()


def formularz_zmiany_hasla(db_, konto: dict, wymagaj_obecnego: bool = True) -> None:
    with st.form("zmiana_hasla", clear_on_submit=True):
        obecne = st.text_input("Obecne hasło", type="password") if wymagaj_obecnego else ""
        nowe = st.text_input("Nowe hasło", type="password", help=f"Co najmniej {rdzen.MIN_DLUGOSC_HASLA} znaków")
        powtorzone = st.text_input("Powtórz nowe hasło", type="password")
        if not st.form_submit_button("Zmień hasło"):
            return
    if wymagaj_obecnego and not rdzen.haslo_pasuje(obecne, konto["haslo"]):
        time.sleep(2)
        st.error("Obecne hasło jest nieprawidłowe.")
    elif nowe != powtorzone:
        st.error("Nowe hasła nie są takie same.")
    elif blad := rdzen.blad_hasla(nowe):
        st.error(blad)
    elif rdzen.haslo_pasuje(nowe, konto["haslo"]):
        st.error("Nowe hasło musi być inne niż obecne.")
    else:
        rdzen.ustaw_haslo(db_, konto["login"], nowe, musi_zmienic=False)
        st.session_state["komunikat_konta"] = "Hasło zmienione."
        st.rerun()


# Drugi poziom (na serwerze): konto użytkownika. Klucze API i pobierania są przypisane do konta.
KONTO = None
if rdzen.KONTA_WYMAGANE:
    _db_konta = rdzen.polacz()
    _login = st.session_state.get("konto")
    _wiersz = rdzen.konto(_db_konta, _login) if _login else None
    KONTO = dict(_wiersz) if _wiersz and not _wiersz["zablokowane"] else None  # blokada działa od razu
    if not KONTO:
        st.session_state.pop("konto", None)
        st.title("Baza klientów B2B")
        # Link z e-maila: ?reset=TOKEN -> ustawienie nowego hasła (token ważny godzinę, działa raz).
        if token := st.query_params.get("reset"):
            k_reset = rdzen.konto_z_tokenu(_db_konta, token)
            if not k_reset:
                st.error("Link do ustawienia hasła jest nieprawidłowy, wygasł albo został już użyty. "
                         "Poproś o nowy przyciskiem „Nie pamiętam hasła”.")
                if st.button("Przejdź do logowania"):
                    st.query_params.clear()
                    st.rerun()
                st.stop()
            st.subheader("Ustaw nowe hasło")
            st.caption(f"Konto: **{k_reset['login']}**")
            with st.form("reset_hasla", clear_on_submit=True):
                nowe = st.text_input("Nowe hasło", type="password",
                                     help=f"Co najmniej {rdzen.MIN_DLUGOSC_HASLA} znaków")
                powtorzone = st.text_input("Powtórz nowe hasło", type="password")
                if st.form_submit_button("Ustaw hasło"):
                    if nowe != powtorzone:
                        st.error("Hasła nie są takie same.")
                    elif blad := rdzen.ustaw_haslo_z_tokenu(_db_konta, token, nowe):
                        st.error(blad)
                    else:
                        st.query_params.clear()
                        st.session_state["komunikat_logowania"] = "Hasło ustawione - zaloguj się nowym hasłem."
                        st.rerun()
            st.stop()
        if komunikat := st.session_state.pop("komunikat_logowania", None):
            st.success(komunikat)
        with st.form("logowanie_konto"):
            st.caption("Zaloguj się na swoje konto.")
            login = st.text_input("Login")
            haslo = st.text_input("Hasło", type="password")
            if st.form_submit_button("Zaloguj"):
                konto, blad = rdzen.zaloguj(_db_konta, login, haslo)
                if konto:
                    st.session_state["konto"] = konto["login"]
                    st.rerun()
                time.sleep(2)
                st.error(blad)
        if rdzen.reset_dostepny():
            with st.expander("Nie pamiętam hasła"):
                with st.form("prosba_o_reset", clear_on_submit=True):
                    st.caption("Podaj login albo adres e-mail konta. Wyślemy link do ustawienia nowego hasła "
                               "na adres e-mail zapisany przy koncie.")
                    kto = st.text_input("Login lub e-mail")
                    if st.form_submit_button("Wyślij link"):
                        rdzen.popros_o_reset(_db_konta, kto)
                        time.sleep(1)
                        st.info("Jeśli takie konto istnieje i ma zapisany adres e-mail, za chwilę dostaniesz "
                                "wiadomość z linkiem (ważny 60 minut). Sprawdź też folder Spam. Jeśli nic nie "
                                "przyjdzie - konto nie ma adresu e-mail; poproś administratora o nowe hasło.")
        st.stop()
    if KONTO["musi_zmienic"]:
        st.title("Ustaw własne hasło")
        st.info(f"Konto **{KONTO['login']}** ma hasło startowe - ustaw własne, żeby przejść dalej.")
        formularz_zmiany_hasla(_db_konta, KONTO, wymagaj_obecnego=False)
        st.stop()
LOGIN = KONTO["login"] if KONTO else None
FIRMA = KONTO["firma"] if KONTO else ""  # listy i firmy na nich widać tylko w obrębie firmy konta
if KONTO and not FIRMA:
    st.error("To konto nie ma przypisanej firmy. Skontaktuj się z administratorem.")
    st.stop()

STATUSY_ZADAN = {"oczekuje": "⏳ oczekuje", "trwa": "🔄 trwa", "wstrzymane": "⏸️ wstrzymane",
                 "gotowe": "✅ gotowe", "blad": "❌ błąd"}


@st.cache_resource
def _start():
    """Raz po uruchomieniu programu: zadania przerwane zamknięciem oznacz do wznowienia."""
    db = rdzen.polacz()
    rdzen.napraw_przerwane(db)
    db.close()
    return True


_start()
db = rdzen.polacz()


def czas_slownie(sekundy: float | None) -> str:
    if not sekundy:
        return "-"
    minuty = round(sekundy / 60)
    if minuty < 1:
        return "poniżej minuty"
    if minuty < 90:
        return f"ok. {minuty} min"
    return f"ok. {minuty / 60:.1f} godz."


def tabela(rekordy: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rekordy)
    kolumny = [p for p in POLA if p in df.columns]
    return df[kolumny].rename(columns=POLA)


def formularz(zrodlo) -> dict:
    """Buduje formularz z listy parametrów źródła."""
    p = {}
    for par in zrodlo.parametry:
        klucz = f"{zrodlo.id}__{par.nazwa}"
        if par.typ == "tekst":
            p[par.nazwa] = st.text_input(par.etykieta, par.domyslna or "", help=par.pomoc or None, key=klucz)
        elif par.typ == "liczba":
            p[par.nazwa] = st.number_input(par.etykieta, value=par.domyslna or 0, help=par.pomoc or None, key=klucz)
        elif par.typ == "wybor":
            p[par.nazwa] = st.selectbox(par.etykieta, par.opcje, help=par.pomoc or None, key=klucz,
                                        index=par.opcje.index(par.domyslna) if par.domyslna in par.opcje else 0)
        elif par.typ == "wielokrotny":
            p[par.nazwa] = st.multiselect(par.etykieta, par.opcje, default=par.domyslna or [],
                                          help=par.pomoc or None, key=klucz, placeholder="Wybierz...")
        elif par.typ == "tak_nie":
            p[par.nazwa] = st.checkbox(par.etykieta, bool(par.domyslna), help=par.pomoc or None, key=klucz)
        elif par.typ == "plik":
            plik = st.file_uploader(par.etykieta, type=["xlsx", "xls", "csv"], help=par.pomoc or None, key=klucz,
                                    disabled=rdzen.malo_miejsca())
            p[par.nazwa] = None
            if plik is not None:
                katalog = rdzen.katalog_importow(FIRMA)
                sciezka = katalog / os.path.basename(plik.name.replace("\\", "/"))  # nazwa z przeglądarki, bez ścieżki
                sciezka.write_bytes(plik.getvalue())
                p[par.nazwa] = str(sciezka)
    return p


def wywolaj(funkcja, *args):
    """Wywołanie źródła z czytelnym komunikatem zamiast śladu błędu."""
    try:
        return funkcja(*args)
    except BladKlucza as e:
        st.error(f"Klucz API: {e}")
    except (ValueError, RuntimeError) as e:
        st.error(str(e))
    except Exception as e:
        st.error(f"Nieoczekiwany błąd: {e.__class__.__name__}: {e}")
    return None


# ================================================================ Pobieranie

def strona_pobieranie():
    st.header("Pobieranie danych")
    if BLEDY:
        for modul, blad in BLEDY.items():
            st.error(f"Nie udało się wczytać źródła `{modul}`:\n```\n{blad}\n```")

    zrodlo = ZRODLA[st.selectbox("Źródło danych", list(ZRODLA), format_func=lambda i: ZRODLA[i].nazwa)]
    st.caption(zrodlo.opis)
    klucze = rdzen.klucze_zrodla(zrodlo, LOGIN)
    brak = [k.etykieta for k in zrodlo.klucze if not klucze.get(k.nazwa)]
    if brak:
        st.warning(f"Brak klucza: {', '.join(brak)}. Dodaj go w zakładce **Klucze API**.")

    with st.container(border=True):
        st.subheader("1. Co pobieramy")
        p = formularz(zrodlo)
        wymagane = st.multiselect(
            "Zapisuj tylko firmy z kontaktem (wystarczy jeden z zaznaczonych)", list(rdzen.POLA_KONTAKTU),
            format_func=rdzen.POLA_KONTAKTU.get, key=f"{zrodlo.id}__kontakty",
            placeholder="Bez filtra - zapisuj wszystkie firmy")
        if wymagane:
            st.caption("Źródło i tak musi sprawdzić każdą firmę, więc pobieranie nie przyspiesza - ale do bazy "
                       "trafiają tylko firmy z kontaktem. W CEIDG e-mail podaje mniej więcej co czwarta firma.")

    with st.container(border=True):
        st.subheader("2. Sprawdź, zanim pobierzesz")
        k1, k2 = st.columns(2)
        with k1:
            if st.button("Policz rekordy", help="Kilka szybkich zapytań - nic nie zapisuje"):
                with st.spinner("Liczę..."):
                    ile = wywolaj(zrodlo.policz, p, klucze)
                if ile is not None:
                    st.session_state["policzone"] = (zrodlo.id, json.dumps(p, sort_keys=True), ile)
            pol = st.session_state.get("policzone")
            if pol and pol[0] == zrodlo.id and pol[1] == json.dumps(p, sort_keys=True):
                st.metric("Pasujących rekordów (szacunek)", f"{pol[2]:,}".replace(",", " "))
                st.caption(f"Czas sprawdzenia wszystkich: {czas_slownie(zrodlo.szacuj_czas(pol[2]))}"
                           + (" · liczba przed filtrem kontaktów" if wymagane else ""))
        with k2:
            n = st.number_input("Ile wierszy podglądu", 1, 25, value=None, placeholder="1-25")
            if st.button("Pokaż podgląd"):
                rekordy = None
                if not n:
                    st.error("Podaj, ile wierszy podglądu pobrać (1-25).")
                else:
                    with st.spinner("Pobieram podgląd..."):
                        rekordy = wywolaj(zrodlo.podglad, p, klucze, n)
                if rekordy is not None:
                    st.session_state["podglad"] = (zrodlo.id, rekordy)
        pod = st.session_state.get("podglad")
        if pod and pod[0] == zrodlo.id:
            if pod[1]:
                st.dataframe(tabela(pod[1]), hide_index=True)
                if wymagane:
                    ok = sum(rdzen.ma_kontakt(r, wymagane) for r in pod[1])
                    st.caption(f"Filtr kontaktów przepuściłby **{ok} z {len(pod[1])}** firm z podglądu.")
            else:
                st.info("Brak rekordów dla tych parametrów.")

    with st.container(border=True):
        st.subheader("3. Pobierz do bazy")
        k1, k2 = st.columns([2, 1])
        nazwa = k1.text_input("Nazwa listy", "", placeholder=f"np. {zrodlo.nazwa} {date.today().isoformat()}",
                              help="Pod tą nazwą znajdziesz rekordy w zakładce Baza firm")
        limit = k2.number_input("Ile firm zapisać (0 = wszystkie)", 0, value=None, step=100, placeholder="np. 100",
                                help="Liczą się tylko firmy zapisane do bazy (po filtrze kontaktów)")
        if limit and zrodlo.szacuj_czas(limit):
            if wymagane:
                k2.caption(f"Szacowany czas: ponad {czas_slownie(zrodlo.szacuj_czas(limit))}, zwykle kilka razy "
                           "dłużej - firmy bez kontaktu też trzeba sprawdzić")
            else:
                k2.caption(f"Szacowany czas: {czas_slownie(zrodlo.szacuj_czas(limit))}")
        malo = rdzen.malo_miejsca()
        if malo:
            st.error(rdzen.KOMUNIKAT_MIEJSCA, icon="💾")
        if st.button("Rozpocznij pobieranie", type="primary", disabled=malo):
            if rdzen.malo_miejsca():
                st.error(rdzen.KOMUNIKAT_MIEJSCA, icon="💾")
            elif not nazwa.strip():
                st.error("Podaj nazwę listy.")
            elif limit is None:
                st.error("Podaj, ile firm zapisać (0 = wszystkie).")
            else:
                zid = rdzen.nowe_zadanie(db, nazwa.strip(), zrodlo.id, {**p, rdzen.FILTR_KONTAKTOW: wymagane},
                                         int(limit), wlasciciel=LOGIN)
                rdzen.uruchom(zid)
                st.success("Pobieranie ruszyło w tle - postęp poniżej. Możesz w tym czasie korzystać z programu.")

    lista_zadan()


@st.fragment(run_every="3s")
def lista_zadan():
    st.subheader("Zadania pobierania")
    db_f = rdzen.polacz()
    if KONTO:  # ten fragment odświeża się sam, bez logowania na górze pliku
        k = rdzen.konto(db_f, LOGIN)
        if not k or k["zablokowane"] or k["firma"] != FIRMA:
            db_f.close()
            st.rerun()
    zadania = db_f.execute("SELECT * FROM zadania WHERE firma = ? ORDER BY id DESC", (FIRMA,)).fetchall()
    malo = rdzen.malo_miejsca()
    if not zadania:
        st.caption("Brak zadań.")
    for z in zadania:
        zrodlo = ZRODLA.get(z["zrodlo"])
        with st.container(border=True):
            k1, k2, k3 = st.columns([4, 2, 2])
            k1.markdown(f"**{z['nazwa']}**  \n{zrodlo.nazwa if zrodlo else z['zrodlo']} · "
                        f"{STATUSY_ZADAN.get(z['status'], z['status'])}"
                        + (f" · uruchomił(a): {z['wlasciciel']}" if z["wlasciciel"] else ""))
            liczba = lambda x: f"{x:,}".replace(",", " ")
            wymagane_z = json.loads(z["parametry"]).get(rdzen.FILTR_KONTAKTOW) or []
            if z["limit_rek"]:
                k2.markdown(f"Zapisano: **{liczba(z['pobrano'])} / {liczba(z['limit_rek'])}**")
                k2.progress(min(z["pobrano"] / z["limit_rek"], 1.0))
            else:
                k2.markdown(f"Zapisano: **{liczba(z['pobrano'])}**")
                if z["szacunek"]:  # bez limitu postęp = ile firm sprawdzono ze wszystkich pasujących
                    k2.progress(min((z["pobrano"] + z["pominieto"]) / z["szacunek"], 1.0),
                                text=f"sprawdzono {liczba(z['pobrano'] + z['pominieto'])} / {liczba(z['szacunek'])}")
            if wymagane_z:
                k2.caption(f"Pominięto bez kontaktu: {liczba(z['pominieto'])} · filtr: "
                           + ", ".join(rdzen.POLA_KONTAKTU[p] for p in wymagane_z))
            if z["status"] == "trwa":
                if k3.button("Wstrzymaj", key=f"stop{z['id']}"):
                    wywolaj(rdzen.wstrzymaj, db_f, z["id"], FIRMA)
            elif z["status"] in ("wstrzymane", "blad", "oczekuje"):
                if k3.button("Wznów", key=f"wznow{z['id']}", disabled=malo,
                             help="Za mało miejsca na dysku serwera" if malo else
                             "Pobieranie użyje Twojego klucza API" if LOGIN else None):
                    wywolaj(rdzen.wznow, db_f, z["id"], FIRMA, LOGIN)
            with k3.popover("Usuń"):
                st.write("Usunąć listę i jej rekordy? Rekordy należące też do innych list zostaną.")
                if st.button("Tak, usuń", key=f"usun{z['id']}"):
                    wywolaj(rdzen.usun_zadanie, db_f, z["id"], FIRMA)
                    st.rerun()
            if z["komunikat"]:
                (st.error if z["status"] == "blad" else st.caption)(z["komunikat"])
    db_f.close()


# ================================================================ Baza firm

def do_excela(df: pd.DataFrame) -> bytes:
    bufor = io.BytesIO()
    with pd.ExcelWriter(bufor, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="Firmy")
        ws = w.sheets["Firmy"]
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, kol in enumerate(df.columns, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = 40 if kol in (
                POLA["nazwa"], POLA["dopasowanie"], POLA["pkd_glowny_nazwa"], POLA["adres"]) else 18
    return bufor.getvalue()


def strona_baza():
    st.header("Baza firm")
    zadania = db.execute("SELECT id, nazwa FROM zadania WHERE firma = ? ORDER BY id DESC", (FIRMA,)).fetchall()
    if not zadania:
        st.info("Baza jest pusta - pobierz dane w zakładce Pobieranie.")
        return
    nazwy = {z["id"]: f"{z['nazwa']} (#{z['id']})" for z in zadania}
    wybrane = st.multiselect("Listy", list(nazwy), default=list(nazwy), format_func=nazwy.get,
                             placeholder="Wybierz...")
    if not wybrane:
        sekcja_usuwania_list()
        return
    df = pd.read_sql(
        f"SELECT DISTINCT r.* FROM rekordy r JOIN zadania_rekordy zr ON zr.rekord_id = r.id "
        f"WHERE r.firma = ? AND zr.zadanie_id IN ({','.join('?' * len(wybrane))})", db, params=[FIRMA, *wybrane])
    # Import z pliku zapisuje liczby jako tekst, CEIDG jako liczby - ujednolicenie dla tabeli i sortowania.
    df["liczba_kodow"] = pd.to_numeric(df["liczba_kodow"], errors="coerce").astype("Int64")

    with st.container(border=True):
        k1, k2, k3 = st.columns(3)
        poziomy = sorted(df["dopasowanie"].dropna().unique())
        dop = k1.multiselect("Dopasowanie", poziomy, default=[x for x in poziomy if not x.startswith("X")],
                             help="A - najpewniejsze, X - odrzucone (szum)", placeholder="Wybierz...")
        woj = k2.multiselect("Województwo", sorted(df["wojewodztwo"].dropna().unique()),
                             placeholder="Wszystkie")
        szukaj = k3.text_input("Szukaj (nazwa, miasto, NIP, e-mail)")
        k1, k2, k3, k4 = st.columns(4)
        z_email = k1.checkbox("Tylko z e-mailem")
        z_tel = k2.checkbox("Tylko z telefonem")
        z_www = k3.checkbox("Tylko ze stroną WWW")
        bez_dup = k4.checkbox("Jeden wiersz na NIP", value=True,
                              help="Ta sama firma z kilku źródeł - zostaje wiersz z największą liczbą kontaktów")

    wszystkich = len(df)
    ukryte = []  # (ile, przez co) - żeby różnica względem „Zapisano” w Pobieraniu była jasna

    def odfiltruj(nowe, opis):
        nonlocal df
        if len(nowe) < len(df):
            ukryte.append((len(df) - len(nowe), opis))
        df = nowe

    if poziomy:
        pominiete = [p.split(" ")[0] for p in poziomy if p not in dop]
        opis = "filtr Dopasowanie" + (f", poziom {', '.join(pominiete)}" if pominiete else "")
        if "X" in pominiete:
            opis += " (X = odrzucone przez ocenę; dodaj X w filtrze, aby je zobaczyć)"
        odfiltruj(df[df["dopasowanie"].isin(dop) | (df["dopasowanie"].isna() & (len(dop) == len(poziomy)))], opis)
    if woj:
        odfiltruj(df[df["wojewodztwo"].isin(woj)], "filtr Województwo")
    for warunek, pole, opis in ((z_email, "email", "„Tylko z e-mailem”"), (z_tel, "telefon", "„Tylko z telefonem”"),
                                (z_www, "www", "„Tylko ze stroną WWW”")):
        if warunek:
            odfiltruj(df[df[pole].fillna("").str.strip() != ""], opis)
    if szukaj:
        maska = pd.Series(False, index=df.index)
        for pole in ("nazwa", "miasto", "nip", "email"):
            maska |= df[pole].fillna("").astype(str).str.contains(szukaj, case=False, regex=False)
        odfiltruj(df[maska], "wyszukiwanie")
    if bez_dup:
        df = df.assign(_kontakty=df[["email", "telefon", "www"]].notna().sum(axis=1))
        z_nip = df[df["nip"].fillna("") != ""].sort_values("_kontakty", ascending=False).drop_duplicates("nip")
        odfiltruj(pd.concat([z_nip, df[df["nip"].fillna("") == ""]]),
                  "„Jeden wiersz na NIP” (ta sama firma z kilku źródeł)")
        df = df.drop(columns="_kontakty")
    df = df.sort_values(["dopasowanie", "wojewodztwo", "miasto", "nazwa"], na_position="last")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Firm", len(df))
    k2.metric("Z e-mailem", int((df["email"].fillna("") != "").sum()))
    k3.metric("Z telefonem", int((df["telefon"].fillna("") != "").sum()))
    k4.metric("Ze stroną WWW", int((df["www"].fillna("") != "").sum()))
    if ukryte:
        def firm(n):
            return "firma" if n == 1 else ("firmy" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "firm")
        st.info(f"Pokazano **{len(df)} z {wszystkich}** firm z wybranych list. Ukryte przez: "
                + "; ".join(f"{p}: **{n}** {firm(n)}" for n, p in ukryte)
                + ". Pobierany plik zawiera tylko pokazane firmy.", icon="🔎")

    widok = df[[p for p in POLA if p in df.columns]].rename(columns=POLA)
    st.dataframe(widok, hide_index=True, height=520)

    k1, k2, _ = st.columns([1, 1, 3])
    k1.download_button("⬇️ Excel", do_excela(widok), f"firmy_{date.today().isoformat()}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    k2.download_button("⬇️ CSV", widok.to_csv(index=False, sep=";").encode("utf-8-sig"),
                       f"firmy_{date.today().isoformat()}.csv", "text/csv")
    sekcja_usuwania_list()


def rekordy_do_usuniecia(db_, ids: list[int]) -> int:
    """Ile firm zniknie po usunięciu list ids - tylko te, które nie należą do żadnej innej listy."""
    if not ids:
        return 0
    znaki = ",".join("?" * len(ids))
    return db_.execute(
        f"SELECT COUNT(*) FROM (SELECT rekord_id FROM zadania_rekordy GROUP BY rekord_id "
        f"HAVING SUM(zadanie_id NOT IN ({znaki})) = 0)", ids).fetchone()[0]


def sekcja_usuwania_list():
    """Usuwanie pobranych list z zakładki Baza firm (to samo co „Usuń” w Pobieraniu, ale kilka naraz)."""
    with st.expander("🗑️ Usuń pobrane bazy"):
        listy = db.execute(
            "SELECT z.id, z.nazwa, z.status, z.wlasciciel, COUNT(zr.rekord_id) AS firm FROM zadania z "
            "LEFT JOIN zadania_rekordy zr ON zr.zadanie_id = z.id WHERE z.firma = ? "
            "GROUP BY z.id ORDER BY z.id DESC", (FIRMA,)).fetchall()
        if not listy:
            st.caption("Nie ma pobranych baz.")
            return
        trwajace = {z["id"] for z in listy if z["status"] == "trwa"}
        opis = {z["id"]: f"{z['nazwa']} (#{z['id']}) · {z['firm']:,} firm".replace(",", " ")
                + (f" · {z['wlasciciel']}" if z["wlasciciel"] else "")
                + (" · TRWA – najpierw wstrzymaj" if z["id"] in trwajace else "") for z in listy}
        do_usuniecia = st.multiselect("Bazy do usunięcia", [z["id"] for z in listy], format_func=opis.get,
                                      placeholder="Wybierz bazy...", key="usun_listy")
        if not do_usuniecia:
            st.caption("Usunięcie listy kasuje ją razem z jej firmami. Firmy, które są też na innych listach, "
                       "zostają. Nie da się tego cofnąć.")
            return
        if trwajace & set(do_usuniecia):
            st.warning("Wybrane pobieranie jeszcze trwa – wstrzymaj je w zakładce **📥 Pobieranie**, potem usuń.")
            return
        n = rekordy_do_usuniecia(db, do_usuniecia)
        ile = f"{n:,}".replace(",", " ")
        st.warning(f"Usuniesz **{len(do_usuniecia)}** {'listę' if len(do_usuniecia) == 1 else 'listy'} i "
                   f"**{ile}** firm (te, których nie ma na innych listach). Tego nie da się cofnąć.")
        potwierdzam = st.checkbox("Rozumiem – usuń bezpowrotnie", key="usun_listy_ok")
        if st.button("Usuń zaznaczone bazy", type="primary", disabled=not potwierdzam):
            for zid in do_usuniecia:
                wywolaj(rdzen.usun_zadanie, db, zid, FIRMA)
            st.session_state.pop("usun_listy", None)
            st.session_state.pop("usun_listy_ok", None)
            st.toast(f"Usunięto {len(do_usuniecia)} baz(y) i {n} firm.", icon="🗑️")
            st.rerun()


# ================================================================ Klucze API

def strona_klucze():
    st.header("Klucze API")
    if LOGIN:
        st.caption(f"Klucze są przypisane do Twojego konta (**{LOGIN}**) i zapisane na serwerze na stałe - "
                   "inni użytkownicy ich nie widzą. Pobierania, które uruchomisz, korzystają z Twoich kluczy "
                   "(także w tle, po wylogowaniu).")
    elif rdzen.KLUCZE_W_PLIKU:
        st.caption("Klucze są zapisywane na serwerze w pliku dostępnym tylko dla programu "
                   "i nie są nigdzie wysyłane poza API danego źródła.")
    else:
        st.caption("Klucze są zapisywane w Menedżerze poświadczeń Windows (nie w plikach programu) "
                   "i nie są nigdzie wysyłane poza API danego źródła.")
    z_kluczami = [z for z in ZRODLA.values() if z.klucze]
    if not z_kluczami:
        st.info("Żadne źródło nie wymaga kluczy.")
    st.info("Wklej klucz i kliknij **Sprawdź i zapisz** - program sprawdzi go w źródle i zapisze tylko "
            "działający. **Sprawdź** testuje wpisany klucz bez zapisywania, a gdy pole jest puste - zapisany.")
    for zrodlo in z_kluczami:
        with st.container(border=True):
            st.subheader(zrodlo.nazwa)
            wpisane = {}
            for k in zrodlo.klucze:
                zapisany = rdzen.odczytaj_klucz(zrodlo.id, k.nazwa, LOGIN)
                st.markdown(f"**{k.etykieta}** - {'✅ zapisany' if zapisany else '⚠️ brak'}")
                if k.pomoc:
                    st.caption(k.pomoc)
                wpisane[k.nazwa] = rdzen.oczysc_klucz(st.text_input(
                    "Nowa wartość", type="password", key=f"klucz_{zrodlo.id}_{k.nazwa}",
                    label_visibility="collapsed", placeholder="Wklej klucz"))
                if st.button("Usuń zapisany", key=f"usunk_{zrodlo.id}_{k.nazwa}", disabled=not zapisany):
                    rdzen.usun_klucz(zrodlo.id, k.nazwa, LOGIN)
                    st.rerun()

            # Do testu: klucze wpisane w polach, a gdzie pole puste - zapisane.
            do_testu = {**rdzen.klucze_zrodla(zrodlo, LOGIN), **{n: w for n, w in wpisane.items() if w}}
            b1, b2, b3, _ = st.columns([1.3, 1, 1, 3])
            sprawdz_zapisz = b1.button("Sprawdź i zapisz", type="primary", key=f"testzap_{zrodlo.id}",
                                       disabled=not any(wpisane.values()))
            sprawdz = b2.button("Sprawdź", key=f"test_{zrodlo.id}")
            zapisz = b3.button("Zapisz bez sprawdzania", key=f"zapisz_{zrodlo.id}",
                               disabled=not any(wpisane.values()))
            if sprawdz or sprawdz_zapisz:
                with st.spinner("Sprawdzam..."):
                    wynik = wywolaj(zrodlo.test_kluczy, do_testu)
                if wynik and sprawdz_zapisz:
                    for nazwa, wartosc in wpisane.items():
                        if wartosc:
                            rdzen.zapisz_klucz(zrodlo.id, nazwa, wartosc, LOGIN)
                    st.session_state["klucz_komunikat"] = f"{wynik} Zapisano."
                    st.rerun()
                elif wynik:
                    st.success(wynik + (" (wpisany klucz nie jest jeszcze zapisany)" if any(wpisane.values()) else ""))
            if zapisz:
                for nazwa, wartosc in wpisane.items():
                    if wartosc:
                        rdzen.zapisz_klucz(zrodlo.id, nazwa, wartosc, LOGIN)
                st.session_state["klucz_komunikat"] = "Zapisano."
                st.rerun()
    if komunikat := st.session_state.pop("klucz_komunikat", None):
        st.success(komunikat)


# ================================================================ Pomoc

# Adresy instrukcji i zgłoszeń są opcjonalne - bez nich przyciski w Pomocy się nie pokazują.
INSTRUKCJA = os.environ.get("BAZA_KLIENTOW_INSTRUKCJA", "")
ZGLOSZENIA = os.environ.get("BAZA_KLIENTOW_ZGLOSZENIA", "")


def strona_pomoc():
    st.header("Pomoc")
    if INSTRUKCJA or ZGLOSZENIA:
        k1, k2, _ = st.columns([1, 1, 1])
        if INSTRUKCJA:
            k1.link_button("Otwórz instrukcję", INSTRUKCJA, type="primary", icon="📖", use_container_width=True)
        if ZGLOSZENIA:
            k2.link_button("Zgłoś problem / kontakt", ZGLOSZENIA, icon="🛠️", use_container_width=True)
    st.markdown(f"""
**Jak pracować z programem**
1. **Klucze API** - wklej klucz dla źródła, które go wymaga (np. token CEIDG) i kliknij *Sprawdź i zapisz*.
2. **Pobieranie** - wybierz źródło i parametry, kliknij *Policz rekordy* i *Pokaż podgląd*, żeby zobaczyć,
   ile i jakich danych dostaniesz. Potem nadaj liście nazwę, ustaw limit i *Rozpocznij pobieranie*.
   Pobieranie działa w tle; można je wstrzymać i wznowić (także po zamknięciu programu).
3. **Baza firm** - filtruj, usuwaj duplikaty po NIP i eksportuj do Excela lub CSV.

**Dopasowanie (A-X)** ocenia, czy firma faktycznie działa w wybranej branży:
A - główny PKD w branży, B - nazwa wskazuje na branżę, C - inna produkcja żywności,
D - handel/gastronomia spożywcza, E - inna branża z profilem spożywczym, X - szum (np. firmy z
dziesiątkami kodów PKD wpisanych "na zapas"). Ocena opiera się tylko na PKD i nazwie.

**Dodawanie nowej bazy danych** - skopiuj `zrodla/_szablon.py` jako nowy plik w katalogu `zrodla/`,
uzupełnij go i uruchom program ponownie. Formularz i miejsce na klucze API pojawią się same.

**Konta** (na serwerze) - każdy użytkownik ma własne klucze API. Pobrane listy widzą, eksportują i usuwają
tylko konta z tej samej firmy; inne firmy ich nie widzą.
Hasło zmienisz w zakładce *Moje konto*; administrator może nadać nowe hasło startowe lub zablokować konto.

**Dane programu**: `{rdzen.PLIK_BAZY}`

**RODO i mailing**: imienne adresy e-mail to dane osobowe, a wysyłka ofert mailem wymaga
uprzedniej zgody (art. 398 Prawa komunikacji elektronicznej). Kolumny *Źródło* i *Data pobrania*
pomagają spełnić obowiązek informacyjny. Przed kampanią warto skonsultować się z prawnikiem.
""")


# ================================================================ Konta

def strona_moje_konto():
    st.header("Moje konto")
    st.markdown(f"**Login:** {KONTO['login']}  \n**Firma:** {FIRMA}  \n**Rola:** {rdzen.ROLE[KONTO['rola']]}  \n"
                f"**E-mail:** {KONTO.get('email') or '- (brak - reset hasła mailem nie zadziała)'}  \n"
                f"**Ostatnie logowanie:** {KONTO['ostatnie_logowanie'] or '-'}")
    if komunikat := st.session_state.pop("komunikat_konta", None):
        st.success(komunikat)
    st.subheader("Zmiana hasła")
    formularz_zmiany_hasla(db, KONTO)
    st.subheader("Adres e-mail")
    st.caption("Na ten adres przyjdzie link, gdy klikniesz „Nie pamiętam hasła” na ekranie logowania.")
    with st.form("zmiana_emaila", clear_on_submit=True):
        email = st.text_input("Nowy adres e-mail", value=KONTO.get("email") or "")
        obecne = st.text_input("Obecne hasło (dla potwierdzenia)", type="password")
        if st.form_submit_button("Zapisz e-mail"):
            if not rdzen.haslo_pasuje(obecne, KONTO["haslo"]):
                time.sleep(2)
                st.error("Obecne hasło jest nieprawidłowe.")
            elif blad := rdzen.ustaw_email(db, KONTO["login"], email):
                st.error(blad)
            else:
                st.session_state["komunikat_konta"] = "Adres e-mail zapisany."
                st.rerun()


def strona_konta():
    st.header("Konta")
    st.caption("Nowe konta zakłada się na serwerze poleceniem `sudo baza-klientow-konta dodaj LOGIN --firma \"NAZWA\"` "
               "- w programie nie ma rejestracji. Konta z tą samą firmą widzą te same listy; firmę zmienia "
               "`sudo baza-klientow-konta firma LOGIN \"NAZWA\"`. Rola administratora (`--admin`) daje dostęp do "
               "kont wszystkich firm, więc nie nadawaj jej klientom.")
    wolne, prog = rdzen.wolne_miejsce_mb(), rdzen.MIN_WOLNE_MB
    (st.error if wolne < prog else st.info)(
        f"**Miejsce na dysku serwera:** wolne {wolne / 1024:.1f} GB, próg blokady pobierania {prog / 1024:.1f} GB. "
        "Poniżej progu nikt nie może uruchomić ani wznowić pobierania, a trwające pobierania same się wstrzymują. "
        "Próg zmienisz zmienną `BAZA_KLIENTOW_MIN_WOLNE_MB` w `/etc/baza-klientow.env`.", icon="💾")
    if komunikat := st.session_state.pop("komunikat_kont", None):
        st.success(komunikat)
    if not rdzen.reset_dostepny():
        st.caption("Reset hasła mailem jest wyłączony (brak `BAZA_KLIENTOW_SMTP` / `BAZA_KLIENTOW_ADRES`).")
    if haslo := st.session_state.pop("nowe_haslo", None):
        st.warning(f"Hasło startowe konta **{haslo[0]}**: `{haslo[1]}`  \nPrzekaż je tej osobie - "
                   "zobaczysz je tylko teraz. Przy logowaniu program poprosi o ustawienie własnego hasła.")
    for k in db.execute("SELECT * FROM konta ORDER BY login").fetchall():
        with st.container(border=True):
            k1, k2 = st.columns([3, 2])
            stan = ("🔒 zablokowane" if k["zablokowane"] else
                    "⏳ czasowo zablokowane (nieudane logowania)" if (k["blokada_do"] or 0) > time.time() else
                    "✅ aktywne")
            k1.markdown(f"**{k['login']}** · {rdzen.ROLE[k['rola']]} · {stan}  \n"
                        f"Firma: {k['firma']}  \n"
                        f"E-mail: {k['email'] or '⚠️ brak (reset hasła mailem nie zadziała)'}  \n"
                        f"Ostatnie logowanie: {k['ostatnie_logowanie'] or '-'}"
                        + (" · czeka na zmianę hasła startowego" if k["musi_zmienic"] else ""))
            if k["login"] == LOGIN:
                k2.caption("To Twoje konto - hasło i e-mail zmienisz w zakładce Moje konto.")
                continue
            with k1.form(f"email_{k['login']}", border=False):
                e1, e2 = st.columns([3, 1], vertical_alignment="bottom")
                email = e1.text_input("E-mail", value=k["email"] or "", key=f"pole_email_{k['login']}",
                                      placeholder="adres do resetu hasła")
                if e2.form_submit_button("Zapisz"):
                    if blad := rdzen.ustaw_email(db, k["login"], email):
                        st.error(blad)
                    else:
                        st.session_state["komunikat_kont"] = f"Zapisano e-mail konta {k['login']}."
                        st.rerun()
            if k2.button("Nowe hasło startowe", key=f"reset_{k['login']}"):
                nowe = rdzen.losowe_haslo()
                rdzen.ustaw_haslo(db, k["login"], nowe, musi_zmienic=True)
                st.session_state["nowe_haslo"] = (k["login"], nowe)
                st.rerun()
            zablokowane = k["zablokowane"] or (k["blokada_do"] or 0) > time.time()
            if k2.button("Odblokuj" if zablokowane else "Zablokuj", key=f"blok_{k['login']}"):
                if zablokowane:
                    db.execute("UPDATE konta SET zablokowane = 0, nieudane = 0, blokada_do = NULL WHERE login = ?",
                               (k["login"],))
                else:
                    db.execute("UPDATE konta SET zablokowane = 1 WHERE login = ?", (k["login"],))
                db.commit()
                st.rerun()


STRONY = {"📥 Pobieranie": strona_pobieranie, "🗂️ Baza firm": strona_baza, "🔑 Klucze API": strona_klucze}
if KONTO:
    STRONY["👤 Moje konto"] = strona_moje_konto
    if KONTO["rola"] == "admin":
        STRONY["👥 Konta"] = strona_konta
STRONY["❓ Pomoc"] = strona_pomoc
with st.sidebar:
    st.title("Baza klientów B2B")
    wybor = st.radio("Menu", list(STRONY), label_visibility="collapsed")
    st.caption(f"Źródła danych: {len(ZRODLA)}")
    st.caption("🌙 Tryb ciemny: menu **⋮** w prawym górnym rogu → **Dark** (jasny: **Light**, "
               "jak w systemie: **System**).")
    if KONTO:
        st.divider()
        st.caption(f"Zalogowano: **{KONTO['login']}** ({rdzen.ROLE[KONTO['rola']]})")
        if st.button("Wyloguj"):
            st.session_state.clear()
            st.rerun()
if rdzen.malo_miejsca():  # widoczne dla wszystkich, na każdej stronie
    st.error(f"**Brak miejsca na dysku.** {rdzen.KOMUNIKAT_MIEJSCA}"
             + (f" [Zgłoś to administracji]({ZGLOSZENIA})" if ZGLOSZENIA else ""), icon="💾")
STRONY[wybor]()
