# URT time semantics mapping

Dokument opisowy dla profilu URT v1. Normatywne reguły pozostają w
[SPEC.md](SPEC.md) i [COMPATIBILITY.md](COMPATIBILITY.md). URT nigdy nie czyta
zegara systemowego ani strefy z locale; wszystkie wartości czasu są jawnie
przekazywane w danych wejściowych.

## Pola i role czasu

| Rola | Pole / API | Znaczenie | Reguły deterministyczne |
| --- | --- | --- | --- |
| Czas zdarzenia | `occurred_at` w zdarzeniu obserwowanym / `urt.at` w deskryptorze | Kiedy fakt lub zdarzenie miało miejsce. | Porządkuje zdarzenia i jest podstawą `occurred_not_before`; nie zależy od czasu zapisu. |
| Czas wiedzy | `recorded_at` zdarzenia + `knowledge_cutoff` selektora | Kiedy system dowiedział się o zdarzeniu. | Zdarzenie jest widoczne tylko gdy `recorded_at <= knowledge_cutoff`; brak `recorded_at` przy aktywnym cutoffie jest odrzucany fail-closed. |
| Czas zaplanowany | `planned_for` / `accepted_plans[(plan_id, revision)][occurrence_id]` | Planowany termin wystąpienia zaakceptowanego planu (np. meczu). | Jest granicą `before`/`after`; nie jest obietnicą wykonania ani wynikiem. |
| Czas rozwiązania | `resolved_at` / `resolution_id` | Moment wywołania resolvera i tożsamość wyniku. | Wpływa na `resolution_id` i `resolved_at`, ale nie zmienia deskryptora wyznaczonego z `reference_now`. |
| Czas odniesienia | `context.reference_now` | Zamrożony moment odniesienia intencji (np. „jutro”). | Ten sam `reference_now` daje ten sam wynik po restarcie, nawet gdy `resolved_at` jest późniejsze. |
| Strefa | `context.timezone` | Jawnie wybrana strefa IANA. | Nigdy nie jest wnioskowana z locale; zmiana strefy zmienia wynik `calendar_window`. |
| Czas lokalny | `dtstart` / `local_time` + `tzid` | Lokalny czas cywilny w przypiętej strefie. | Luka DST jest odrzucana lub pomijana zgodnie z profilem; fold wybiera wcześniejsze wystąpienie. |

## Przykłady rozróżnienia ról

- `occurred_at = 10:04`, `recorded_at = 10:10`, `knowledge_cutoff = 10:05`:
  zdarzenie istnieje czasowo, ale nie jest jeszcze znane — selektor go nie widzi.
- `planned_for = 18:00`, `before` z `margin = PT10M`: granica to `17:50`;
  `resolved_at = 09:00` lub `09:05` nie przesuwa granicy.
- `reference_now = 2026-03-28T23:30:00Z` + `timezone = Europe/Warsaw` daje
  inny `calendar_window` niż ta sama chwila w `UTC`; późniejsze `resolved_at`
  nie zmienia wyznaczonego okna.

## Zasady błędów

- Brak wymaganego czasu lub jawnie błędny zapis kończy się `URTError`.
- `knowledge_cutoff` bez poprawnego `recorded_at` jest fail-closed.
- `while` / `until` wymagają dodatniego ograniczenia czasu (`maximum_duration`
  albo `timeout`); brak ograniczenia jest błędem walidacji.
- Resolver nie wykonuje efektów ubocznych, nie tworzy celów i nie wywołuje
  sieci; `dispatch_allowed` opisuje wyłącznie gotowość wyniku.
