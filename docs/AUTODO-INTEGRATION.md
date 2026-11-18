# URT0.2.0 i Autodo0.2.0

URT pozostaje osobną biblioteką. Materializer odnawia ograniczony horyzont i
przekazuje jednorazowe cele do rzeczywistego `Store.create_goal`. Autodo prowadzi
ich wykonanie, używając rejestru operacji oraz SubLLM. Nie dodajemy modelu na GPU.

## Trzy bazy i dwie role procesów

- **Materializer state:** niezmienna konfiguracja, kursor, aktywna partia, lease/fence.
- **Delivery ledger:** powiązania, wystąpienia, frozen specs, decyzje, próby i ACK.
- **Autodo Store:** cele, akcje, receipty, event log, UUID i generacja.

Materializer tworzy cele; worker je wykonuje. Oba procesy mogą działać
niezależnie. Pliki baz muszą być różne. Kursor jest dowodem rozstrzygnięcia
handoff, nie zakończenia celu. Szczegóły są w [MATERIALIZER](MATERIALIZER.md).

## Nowa instalacja

Z katalogu projektu URT, po instalacji obu pakietów i zależności:

```bash
autodo --state-dir .state/autodo init
urt autodo identity --autodo-db .state/autodo/autonomy.db > .state/identity.json

urt schedule --dtstart 2026-11-19T09:00:00 --tzid Europe/Warsaw \
  --rrule 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;COUNT=20' \
  --output .state/office-time.json
urt binding .state/office-time.json --id office-addition-v1 \
  --template examples/goal-template.json --window PT5M \
  --misfire skip --grace PT30S --output .state/binding.json

urt_target_id="$(python -c 'import json; print(json.load(open(".state/identity.json"))["target_id"])')"
urt materializer config .state/office-time.json --binding .state/binding.json \
  --id office-materializer-v1 --target-id "$urt_target_id" \
  --start 2026-11-19T00:00:00Z --batch-seconds 3600 \
  --lookahead-seconds 86400 --max-batches 24 --output .state/materializer.json
urt materializer init --config .state/materializer.json --state .state/cursor.sqlite
urt materializer tick --state .state/cursor.sqlite --ledger .state/deliveries.sqlite \
  --autodo-db .state/autodo/autonomy.db --now 2026-11-18T12:00:00Z
urt materializer status --state .state/cursor.sqlite
```

Daty są scenariuszem demonstracyjnym. `tick` używa jawnego czasu, a `run`
próbkuje rzeczywisty zegar UTC. Start konfiguracji wybierz zgodnie z intencją
harmonogramu. Nie zastępuj nim nieprzetworzonej historii.

Do pracy ciągłej:

```bash
urt materializer run --state .state/cursor.sqlite --ledger .state/deliveries.sqlite \
  --autodo-db .state/autodo/autonomy.db --poll-seconds 10
```

Można ograniczyć uruchomienie przez `--max-ticks 1` i zmniejszyć budżet ticka
przez `--max-batches`. Każdy tick zapisuje jeden obiekt JSON na stdout.
SIGINT/SIGTERM przerywają oczekiwanie. Błąd nierozstrzygniętego przekazania kończy
CLI z kodem2 i pozostawia partię do wznowienia. Plików stanu nie trzeba odtwarzać
od zera. Po twardym zabiciu procesu nowy właściciel czeka na wygaśnięcie lease.

Worker jest osobny:

```bash
autodo --state-dir .state/autodo run
```

Przed jego użyciem skonfiguruj rzeczywisty SubLLM i modele według Autodo.
To polecenie może uruchamiać operacje. Przykład `materializer_demo.py` używa
wyłącznie lokalnego dodawania i modelu, który odmawia każdej inferencji, aby
sprawdzić deterministyczne recovery.

## Nadal dostępny jest ręczny ograniczony handoff

`urt autodo plan` oraz `urt autodo apply` pozostają użyteczne do pojedynczego
horyzontu. Plan nie importuje SDK i nie zapisuje baz. Apply wymaga nowego Store
lub jawnego trybu zgodności starego SDK (`--legacy-path-identity`). Ten tryb
zachowuje ograniczenia identyfikacji ścieżką; nie jest używany przez opisany run.

| URT | Wejściowy GoalSpec |
|---|---|
| due | not_before |
| due+window lub interval.end | deadline |
| binding ID + reference + occurrence ID | stabilny id |
| szablon | objective, input, success, budżety |
| jedno wystąpienie | max_runs=1 |

Nie dopisujemy metadanych URT do zamkniętego GoalSpec. `start_at` i `deadline_at`
są nazwami w projekcji odczytu, nie polami wejściowymi. `repeat_seconds` pozostaje
completion-relative w Autodo; adapter nie używa go do URT rate/schedule.

## Aktualizacja wcześniejszego stanu

1. Zatrzymaj procesy korzystające z baz.
2. `autodo --state-dir DIR store migrate --backup NOWA_SCIEZKA` aktualizuje v1,
   wykonując wcześniej spójną kopię i nadając trwałą tożsamość.
3. `urt autodo identity --autodo-db PATH` pokaże nowy target_id i legacy_path_target_id.
4. Dla każdego starego bindingu wykonaj `urt autodo upgrade-target --ledger LEDGER
   --autodo-db PATH --binding-id ID --expected-old-target LEGACY_ID`.
5. Zainicjalizuj nowy materializer z rozstrzygniętym początkiem i mocnym target_id.

Upgrade odczytuje wszystkie wcześniej próbowane/potwierdzone cele i porównuje
frozen spec. Nie wykonuje create. Receipt, pin i audyt przejścia są spójnie
zatwierdzane; brak lub niezgodność dowodu powodują odmowę. Ta operacja nie
akceptuje dowolnej nowej bazy ani zmiany UUID po konflikcie.

Generacja jest jawna. Podmiana inną bazą z innym UUID/generacją jest wykrywana;
przywrócenie dokładnej kopii ze starymi identyfikatorami wymaga procedury
operatorskiej i zwiększenia generacji. Wydanie nie rekoncyliuje automatycznie
niezgodnych kopii wszystkich trzech baz.

## Co zmienia Autodo0.2

- Recovery wykorzystuje zweryfikowany receipt aktualnego cyklu przed następną inferencją.
- Deadline jest wybierany niezależnie od next_wake i prowadzi do jednokrotnego przejścia.
- Nieznany format bazy nie dostaje DDL ani automigracji.
- Store UUID/generacja są sprawdzane również wewnątrz operacji Store.

To lokalnie kwalifikowane zmiany odpowiadające AUTO-001, AUTO-002 i AUTO-008.
Pozostają otwarte m.in. AUTO-003 i AUTO-004 oraz kwalifikacja z rzeczywistym
modelem i efektami zewnętrznymi. Szczegóły dowodu są w [VALIDATION](../evidence/VALIDATION.md).
