# Baza klientów B2B (CEIDG)

Aplikacja webowa, która buduje listy potencjalnych klientów z publicznego rejestru CEIDG. Pobiera firmy według branży i województwa, ocenia, czy naprawdę działają w tej branży, i eksportuje wynik do Excela lub CSV.

> **Program jest płatny.** Kod można tu przeczytać, ale używanie, kopiowanie i zmienianie wymaga kupionej licencji. Napisz: [gorczyca.szymon@outlook.com](mailto:gorczyca.szymon@outlook.com). Szczegóły są w pliku [LICENSE](LICENSE).

<img src="grafika/wstega.webp" alt="Wstęga autora: © Szymon Gorczyca, GitHub Project" width="260" align="right">

**Bez licencji** wstęga autora zajmuje pół ekranu na każdej stronie programu. Znika dopiero po dodaniu pliku licencji. Nie wolno jej usuwać ani zasłaniać.

*In English: a Streamlit app that builds B2B lead lists from CEIDG, the Polish register of sole traders. It works around the API limits, resumes interrupted jobs and scores how well each company fits the chosen industry. Source available for reading only; any use requires a paid license. Unlicensed copies show the author's ribbon across half of the screen.*

![Zakładka „Baza firm” z filtrami, licznikami i tabelą](docs/baza-firm.png)

Firmy na zrzucie są zmyślone. W repozytorium nie ma danych firm, kont ani kluczy API.

## Co robi

- **Pobieranie w tle.** Zadanie działa na serwerze po zamknięciu przeglądarki. Można je wstrzymać i wznowić od miejsca przerwania.
- **Podgląd przed startem.** Program liczy pasujące firmy, szacuje czas i pokazuje kilka pierwszych rekordów.
- **Ocena dopasowania od A do X.** Wiele firm wpisuje kody PKD na zapas, więc liczy się główny kod, nazwa firmy i udział kodów z branży.
- **Filtry i eksport.** Kontakt, województwo, szukanie i jeden wiersz na NIP. Plik zawiera dokładnie to, co widać w tabeli.
- **Import z Excela i CSV.** Kolumny są rozpoznawane po nagłówkach, także angielskich i bez polskich znaków.
- **Konta i firmy.** Każdy użytkownik ma własny token CEIDG, a pobrane listy widzą tylko konta z tej samej firmy. Administrator może nadać hasło startowe albo zablokować konto.
- **Kolejne źródła bez zmian w programie.** Nowy plik w `zrodla/` sam dostaje formularz i miejsce na klucz. Wzór: [`zrodla/_szablon.py`](zrodla/_szablon.py).

## Najciekawsza część: limity CEIDG

API Hurtowni Danych v3 pozwala na 50 zapytań w 3 minuty i 1000 na godzinę. Po przekroczeniu blokuje dostęp na 180 sekund. Dalekie strony wyników odpowiadają bardzo wolno, a dane kontaktowe są dopiero w szczegółach firmy, najwyżej pięciu w jednym zapytaniu.

Dlatego program ([`zrodla/ceidg.py`](zrodla/ceidg.py)):

1. **Dzieli wyniki według daty rozpoczęcia działalności.** Gdy zakres ma ponad 250 firm, tnie go na pół, aż każda część będzie krótka.
2. **Zapisuje ukończone zakresy.** Po restarcie serwera wraca do pierwszego nieukończonego.
3. **Trzyma jeden wspólny odstęp 3,7 s** dla wszystkich zadań naraz, więc dwa pobierania nie przekroczą limitu.
4. **Wysyła token tylko pod adres API**, nawet gdy odpowiedź zawiera link do innej strony.

Daje to około 4 tysięcy firm na godzinę.

## Bezpieczeństwo

- Hasła są zapisane jako scrypt z osobną solą. Po pięciu błędach konto blokuje się na 15 minut.
- Komunikat logowania nie zdradza, czy konto istnieje.
- Link do zmiany hasła działa raz i przez godzinę. W bazie jest tylko jego skrót SHA-256.
- Listy, rekordy i importowane pliki każdej firmy są osobno. Program sprawdza to przy każdym odczycie, eksporcie, wznowieniu i usunięciu.
- Administrator zarządza kontami wszystkich firm, więc ta rola jest tylko dla właściciela serwera.
- Klucze API leżą w sejfie systemowym, a na serwerze w pliku z prawami `600`, osobno dla każdego konta.
- Program słucha tylko na `127.0.0.1`. Przykład dla nginx dodaje drugie hasło i nagłówki bezpieczeństwa.
- Gdy na dysku zostaje mało miejsca, pobierania same się wstrzymują.

## Uruchomienie (dla posiadaczy licencji)

Potrzebny jest Python 3.12 lub nowszy i własny, bezpłatny token z [dane.biznes.gov.pl](https://dane.biznes.gov.pl/).

```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m streamlit run app.py
```

Otrzymany plik `licencja.txt` zapisz w katalogu `dane/` i uruchom program ponownie. Podpis licencji sprawdza [`licencja.py`](licencja.py), bez łączenia się z internetem.

Token wklejasz w zakładce **Klucze API**. Pliki dla serwera (systemd, nginx, ustawienia) są w katalogu [`wdrozenie/`](wdrozenie/). Konta zakłada się poleceniem `konta.py dodaj LOGIN --firma "NAZWA"`. Konta z tą samą firmą widzą te same listy.

Po aktualizacji ze starszej wersji każde konto dostaje osobną firmę o nazwie swojego loginu. Konta jednej firmy łączy polecenie `konta.py firma LOGIN "NAZWA" --z-listami`. Przed aktualizacją zrób kopię katalogu `dane/`.

Testy używają udawanego API, więc nie potrzebują tokenu ani sieci:

```sh
.venv/bin/python -m unittest discover -s testy
```

## Dane osobowe

CEIDG jest publiczny, ale dane przedsiębiorców to nadal dane osobowe. Kto pobiera listę, odpowiada za zgodność z RODO, w tym za obowiązek informacyjny. Wysyłanie ofert mailem wymaga wcześniejszej zgody odbiorcy (art. 398 Prawa komunikacji elektronicznej).

## Licencja

Copyright © 2026 Szymon Gorczyca. Wszelkie prawa zastrzeżone. To nie jest projekt open source. Zobacz [LICENSE](LICENSE).
