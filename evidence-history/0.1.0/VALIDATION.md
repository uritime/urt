# Walidacja URT 0.1.0

**Data wykonania: 18 listopada 2026. Wynik: 111 testów PASS, 0 failures,
0 errors, 0 skipped. Instalacja offline w świeżym venv: PASS.**

Środowisko wykonania: Python 3.12.14, Linux; `tzdata==2026.6` (IANA 2026f),
`rfc8785==0.1.4`. Deklarowana minimalna wersja Python to 3.11, lecz bieżące
wykonanie nie stanowi osobnego testu Python 3.11, Windows ani macOS.

## Zestaw testów

Wykonana komenda z katalogu projektu:

```bash
AUTODO_SOURCE=/workspace/scratch/5826d9eeb7ba/autodo \
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src \
python3 -m unittest discover -s tests -v
```

Wynik runnera:

```text
Ran 111 tests in 6.075s
OK
```

| Moduł testów | Liczba | Sprawdzony zakres |
|---|---:|---|
| test_core | 18 | Normalizacja, hash/JCS, URI, rejestr, granice, relative/rate, 13 relacji |
| test_recurrence | 34 | DAILY/WEEKLY/MONTHLY, DST, COUNT/UNTIL/EXDATE, pin TZif, ograniczanie pracy |
| test_regressions | 8 | Drift wersji rejestru, race inicjalizacji, uszkodzony schemat, skrajne dane wejściowe, resource link |
| test_autodo | 36 | Planowanie, misfire, staging/replay, target pin, lost ACK, walidacja i trwałość ledgeru |
| test_autodo_real | 7 | Rzeczywisty lokalny Store Autodo 0.1.1, bez workera i modelu |
| test_cli | 8 | Publiczny CLI, brak importu SDK przy planowaniu, brak zapisu po błędzie, jeden dodatkowy real Store smoke |
| **Razem** | **111** | **0 pominiętych w tym wykonaniu** |

W `test_recurrence` jeden test odtwarza 18 wektorów z
`tests/vectors/recurrence.json`. Nie dodajemy tych wektorów drugi raz do liczby
111 testów. Przypadki obejmują m.in. Warszawę, półgodzinne przejście Lord Howe
i pominięty dzień w Apia.

Bez ustawienia `AUTODO_SOURCE` runner jawnie pomija 7 testów klasy real Store
i jeden test CLI apply, zamiast udawać integrację z niedostępnym SDK.

## Wynik rzeczywistego Store

CLI `apply` do tymczasowej bazy utworzyło jeden cel, a ponowienie dało
`submitted=0, replayed=1`. Po obu wywołaniach baza zawierała:

- jeden cel w stanie `scheduled`;
- jedno zdarzenie `goal.created`;
- zero akcji;
- identyczny goal ID i specyfikację z `not_before`, `deadline`, `max_runs=1`;
- brak `repeat_seconds`.

Pozostałe testy rzeczywistego Store obejmowały utratę odpowiedzi po commit,
normalizację liczbową i odtworzenie dokładnej specyfikacji, zachowanie stanu
anulowanego celu, zamrożenie kotwicy i odrzucenie zmiany docelowej ścieżki.
Wygasłe okno nie było otwierane ponownie. `acknowledged` oznacza wyłącznie
potwierdzenie materializacji.

`autodo-core-unchanged.json` dokumentuje porównanie **16 plików źródłowych**
bieżącego Autodo z wcześniej przygotowanym archiwum 0.1.1: wszystkie bajty
identyczne. URT nie oznacza napraw AUTO-001/002/003/004/008 jako wykonanych.

## Instalacja z wydania offline

Zbudowano koło `uritime_urt-0.1.0-py3-none-any.whl` i dołączono dwa niezmienione
koła zależności. Następnie utworzono nowy venv bez systemowych pakietów:

```bash
python -m pip install --no-index --find-links wheelhouse uritime-urt==0.1.0
```

Sprawdzono, że moduł jest importowany z tego zainstalowanego koła, a Autodo nie
jest dostępne w venv. W tym środowisku poprawnie działały:

- `urt --version`, walidacja deskryptora i ekspansja pięciu dni roboczych;
- utworzenie bindingu i `autodo plan` bez Autodo;
- `examples/temporal_demo.py`: 09:00 w Warszawie przeliczone na 08:00 UTC
  28 marca oraz 07:00 UTC 29 i 30 marca 2026;
- relative: 12:00 UTC + 600 sekund = 12:10 UTC.

Wszystkie **16 plików kodu/danych pakietu** w kole odpowiadało bajtom źródeł.
Schemat JSON draft 2020-12 przeszedł kontrolę schematu, a wszystkie sześć
dołączonych deskryptorów przykładowych przeszło jego walidację.
Samo JSON Schema nie zastępuje walidatora semantycznego URT.

Wyniki maszynowe: `offline-smoke.json`, `offline-command-output.json`,
`demo-output.json`. Hashe trzech wheels znajdują się w `offline-smoke.json`
oraz manifeście całej paczki. Pobrany wheel tzdata odpowiada opublikowanemu
SHA-256 `0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec`.

## Granice dowodu

Testy potwierdzają opisany zakres parsera, resolvera, rejestru, adaptera i CLI.
Nie uruchamiano LLM, SubLLM, GPU, Dockera, workera ani zewnętrznej operacji.
Nie wykonano publikacji GitHub/PyPI, rejestracji IANA, testu obciążeniowego
ani pomiaru terminowości na docelowym sprzęcie.

Nie jest deklarowana pełna zgodność z iCalendar ani globalne exactly-once.
Pin ścieżki nie wykrywa podmiany bazy pod tą samą ścieżką. Rozwinięcie opiera
się na przypiętych danych stref i jawnym horyzoncie; wydanie nie zawiera
samoczynnie odnawiającego go daemona. Te granice pozostają niezależne od
pozytywnego wyniku testów.
