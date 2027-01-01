# Aktualizacja URT Artifact Graph 0.5.0 → 0.6.0

## Docelowe miejsce

| Pole | Wartość |
|---|---|
| Repozytorium | uritime/urt; prywatne według odczytu właściciela |
| Katalog pakietu | packages/urt-artifact-graph |
| Wersja aktualizowana | urt-artifact-graph 0.5.0 → 0.6.0 |
| Wersja głównego URT | Bez zmiany |
| Istniejące zadanie | PLF-44629, zgłoszenie #40 |
| Gałąź pierwszej publikacji | ticket/039-urt-graph-replay; pozostaje przeznaczona do wprowadzenia 0.5.0 |

Położenie i wyniki lokalnej integracji pochodzą z przekazanego dziennika właściciela. Połączenie GitHub użyte do przygotowania 0.6.0 zwracało 404 dla repozytorium i zgłoszenia. Aktualny HEAD, stan PR i bezwzględna ścieżka na komputerze właściciela pozostają niezweryfikowane. Nie nadano im zastępczych wartości.

## Co zmienia 0.6.0

| Obszar | Zmiana | Skutek |
|---|---|---|
| Diagnostyka | Osiem etapów od zgłoszenia do odbioru, pierwszy brak i ograniczenia przyczyny | Nowe urt-diagnose; UNKNOWN odróżnione od udokumentowanego NOT_RUN |
| Dane historyczne | Nowy korpus z metadanymi wskazanych PR, syntetycznymi wariantami i osobnymi obserwacjami właściciela | Scalenie pozostaje odrębne od potwierdzonego wdrożenia |
| D1 | Istniejący natywny kontrakt SubLLM/System One i aliasy OQLLM | D1 nie trafia do Chat API; brak runtime/modelu zatrzymuje ścieżkę |
| Doradca | Wersjonowane pytania, prawdopodobieństwa, odmowa i koperta pochodzenia | Nowe urt-advise; SHA wejścia, źródła, ograniczenia i czas URT |
| Benchmark | Ten sam korpus diagnostyczny dla reguł i opcjonalnego modelu | --no-model daje jawne NOT_RUN oraz null dla jakości modelu |
| CoTutorial | Osobna ośmioetapowa recepta integracji i checker | Pierwsze braki wszystkich przypadków; PASS sond nie oznacza produkcyjnego wykonania etapów |
| Aktualizacja | Manifest preimage/target i najwyżej 15 plików na partię | Lokalna zmiana lub niepełne 0.5.0 blokuje nadpisanie |

Piny rdzenia replay, migawka #801/#458, profile projektów i piny natywnego laboratorium są zachowane. Nowy korpus nie jest przedstawiany jako odzyskane bajty wcześniejszych zestawów 76/59/30/6 testów.

## 1. Dokończenie bazy 0.5.0

Potwierdź, że oba etapy wcześniejszego eksportu 0.5.0 znajdują się w docelowej bazie i mają wymagane niezależne wyniki. Aktualizacja oczekuje kompletu **25 plików publicznego eksportu 0.5.0**. Nie nakładaj jej na częściową pierwszą publikację.

Zachowaj istniejącą konfigurację wykrywania testów w monorepo. Narzędzie nie dotyka głównego pyproject.toml, pytest.ini, plików workflow, konfiguracji Validatora ani wersji głównego URT. Pliki laboratoryjne i raporty z pełnego ZIP-u nie są kopiowane do publicznego eksportu.

## 2. Porównanie przed zapisem

Rozpakuj pełną paczkę obok repozytorium. Z jej katalogu sprawdź manifest, zanim uruchomisz generowanie nowych raportów. Podstaw rzeczywistą ścieżkę checkoutu uritime/urt:

```sh
sha256sum --check SHA256SUMS
URT_REPO_PATH=/absolute/path/to/urt
python3 -B update/apply_update.py --repo "$URT_REPO_PATH"
```

Domyślna komenda tylko odczytuje pliki. Sprawdza origin, położenie, komplet starego eksportu i SHA każdego zarządzanego pliku. Zwraca konflikty i stan partii. READY oznacza możliwość lokalnego zastosowania paczki, nie zgodę produkcyjną.

Jeżeli masz poprawki własne, porównaj je i przygotuj świadome scalenie na nowej gałęzi. Nie zmieniaj manifestu, aby wymusić przejście. Manifest jest przygotowany dla dokładnych bajtów publicznego eksportu dostarczonego w 0.5.0.

## 3. Partie i przeglądy

`update/manifest.json` zawiera identyfikatory partii, kolejność, pełne ścieżki i sumy przed/po. `update/patches/` zawiera różnice do przeglądu. Każda partia obejmuje najwyżej 15 zmienionych plików.

Użyj nowej gałęzi przydzielonej zgodnie z zasadami repozytorium. Updater odmawia zapisu na main/master i na wcześniejszej gałęzi ticket/039-urt-graph-replay.

```sh
python3 -B update/apply_update.py --repo "$URT_REPO_PATH" \
  --apply --batch 01-diagnostics
```

Po sprawdzeniu pierwszej partii utwórz osobny PR. Kolejna partia ma być osobnym PR opartym na zaakceptowanej poprzedniej zmianie. Sam podział commitów w jednym PR nie zapewnia limitu 15 plików na PR.

```sh
python3 -B update/apply_update.py --repo "$URT_REPO_PATH" \
  --apply --batch 02-native-advice-release
```

Updater nie wykonuje git commit, push, merge ani publikacji. Zapisuje kopie zmienianych plików i pokwitowanie pod update/receipts/. Ponowne zastosowanie tej samej partii jest idempotentne. Przy błędzie zapisu przywraca wcześniejsze pliki, o ile nie pojawiła się równoległa lokalna zmiana; stan odzyskania jest zapisany w pokwitowaniu.

## 4. Testy pakietu i monorepo

Z packages/urt-artifact-graph:

```sh
PYTHONPATH=src python3 -BS -m unittest discover -s tests
```

W głównym katalogu odtwórz dokładne polecenie istniejącego workflow. Zachowaj dodaną wcześniej konfigurację pythonpath/test discovery. Po ostatniej partii zbuduj wheel i sdist, wykonaj twine check --strict w istniejącym środowisku publikacyjnym i sprawdź instalację bez indeksu.

Po instalacji:

```sh
urt-replay --examples
urt-profile --matrix
urt-diagnose --cases --json
urt-assist --offline-demo
urt-advise --offline-demo
urt-advise --benchmark --no-model
```

Pełna paczka laboratoryjna ma dodatkową kwalifikację:

```sh
python3 -BS tools/qualify_offline.py --include-standards --include-release
python3 -BS tools/check_integration.py
```

## 5. Natywne wykonanie i odbiór

W środowisku właściciela wykonaj nowe recepty CoTutorial z natywnym CLI i kernelem Rust. Wynik dziesięciu kroków 0.5.0 nie zastępuje nowego przebiegu kwalifikacyjnego i nowej recepty integracji 0.6.0. Instrukcje są w START.md i docs/INTEGRATION-COTUTORIAL.md.

Rzeczywisty D1 wymaga dostępnego modelu i zgodnego przypiętego runtime SubLLM. Lokalny adres prowadzący do pośrednika nie potwierdza obecności modelu ani miejsca inferencji. Zachowaj brak fallbacku i NOT_RUN do czasu zakończenia rzeczywistego benchmarku. Piny i interfejs opisują docs/D1.md oraz docs/ADVISORY.md.

Do istniejącego PLF-44629 / #40 dołącz odczyt nowej wersji: repozytorium, ścieżkę, dokładne base/head, testedTree, manifest środowiska, wersję pakietu, wynik każdej grupy testów, skróty raportów i niezależną ocenę Validatora. Zmiana wersji pakietu nie stanowi dowodu wdrożenia. Wellmanifest pozostaje INCOMPLETE, produkcja HOLD.

## Reguła dla następnych wydań

Każda kolejna wersja dostarcza dokładną bazę aktualizacji i jej SHA, manifest dodanych/zmienionych/usuniętych plików, ścieżkę w monorepo, rozróżnienie wersji pakietu i głównego URT, migracje danych/kontraktów, odwracalną procedurę lokalną, partie zgodne z limitem repozytorium oraz wyniki dla finalnych bajtów z jawnym NOT_RUN. PASS różnych wariantów pozostaje rozdzielony do czasu potwierdzenia tożsamości źródeł i ponownej kwalifikacji.
