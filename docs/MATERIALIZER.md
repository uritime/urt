# Trwały materializator URT

Materializator przetwarza kolejne **skończone zakresy czasu** i przekazuje ich wystąpienia przez `DeliveryLedger`. Pamięta kursor, zamrożoną konfigurację oraz dokładny zakres niedokończonej partii. Restart nie wyznacza nowego zakresu w miejsce poprzedniego.

Kursor oznacza, że wszystkie wystąpienia przed nim mają potwierdzone przekazanie albo jawny terminalny wynik nieprzekazania. **Nie oznacza wykonania celów ani spełnienia ich warunków sukcesu.** Materializator nie uruchamia workera Autodo, operacji, modelu ani proxy.

## API

```python
from uritime_urt.materializer import Materializer, normalize_config

config = normalize_config(configuration_dict)
job = Materializer("state/cursor.sqlite", config)

# Oddzielne, jawnie przygotowane DeliveryLedger oraz sink.
result = job.tick(
    now=observation_time,       # aware datetime; bez niejawnego datetime.now()
    owner="scheduler-process-1",
    ledger=delivery_ledger,
    sink=store_sink,
    max_batches=3,              # opcjonalnie: tylko zmniejsza limit z konfiguracji
)

status = job.status()
same_job = Materializer("state/cursor.sqlite")  # wymaga istniejącej poprawnej bazy
immutable_config_copy = same_job.config
```

`Materializer(path, config)` tworzy stan albo sprawdza identyczność istniejącej konfiguracji. Podanie innej konfiguracji pod tym samym plikiem kończy się `materializer_conflict`. Konstruktor bez konfiguracji otwiera wyłącznie istniejący stan; brak pliku nie tworzy bazy. Właściwość `config` zwraca kopię, więc jej modyfikacja nie zmienia działającego materializatora.

`normalize_config` waliduje dane przed utworzeniem katalogu i połączeniem SQLite. Normalizacja harmonogramu może odczytać przypięty zasób TZif, ale nie tworzy bazy i nie importuje SDK Autodo. `tick` sprawdza jawny czas, owner, limity i target przed zmianą stanu. Obliczenie nowego planu również poprzedza claim i zapis partii; np. `occurrence_limit` nie pozostawia pustej, zablokowanej rezerwacji.

## Zamrożona konfiguracja

Format jest zamknięty i wersjonowany przez `schema="urt.materializer/v1"`.

| Pole | Znaczenie | Wartość domyślna / limit |
|---|---|---|
| `id` | Nazwa konfiguracji w bazie stanu | Wymagane, niepusty ograniczony tekst |
| `descriptor` | Pełny znormalizowany descriptor URT | Wymagany; wraz z pinem tzdb dla schedule |
| `binding` | Pełne wiązanie `urt.autodo-binding/v1` | Wymagane; reference musi odpowiadać descriptorowi |
| `target_id` | Tożsamość odbiorcy | Wymagane; musi zgadzać się z `sink.target_id` |
| `start` | Początkowy kursor i kotwica granic partii | Wymagany jawny moment; normalizacja do UTC |
| `anchors` | Zaobserwowane czasy używane przez relative | `{}`; dla relative dokładnie jedna wymagana kotwica |
| `batch_seconds` | Odstęp między granicami partii | 60; zakres 1–315576000 |
| `lookahead_seconds` | Jak daleko wolno planować od `now` | 0; zakres 0–315576000 |
| `limit` | Maksymalna liczba wystąpień w partii | 100; zakres 1–10000 |
| `max_scan` | Budżet ekspansji pojedynczej partii | 100000; zakres 1–1000000 |
| `max_batches` | Maksymalna liczba zakończonych partii w tick | 10; zakres 1–100 |
| `lease_seconds` | Długość pojedynczej dzierżawy partii | 30; zakres 1–3600 |

Wszystkie liczby w tabeli są liczbami całkowitymi, bez akceptowania `bool` jako liczby. Konfiguracja ma limit 1 MiB po kanonizacji, maksymalną głębokość 64 i budżet 20000 węzłów JSON. Normalizacja dodaje jawne wartości domyślne. Hash całej konfiguracji jest sprawdzany podczas późniejszego użycia stanu.

Na pierwszym claimie materializator przypina również kanoniczną ścieżkę **ledgera dostarczeń**. Następne wywołanie z inną księgą zostaje odrzucone. Stan kursora i ledger muszą być różnymi plikami. To pin ledgera materializatora; mocna tożsamość docelowego Store nadal pochodzi z UUID i generation, a nie z jego ścieżki.

Zmiana descriptora, kotwicy, targetu, okresu partii lub limitów wymaga nowej konfiguracji i osobnego, jawnie wybranego stanu początkowego. V1 nie udostępnia automatycznego „reset cursor” ani cichej edycji istniejącego zadania. W szczególności nie należy usuwać stanu lub księgi w celu obejścia niepewnego wyniku dostarczenia.

## CLI

CLI udostępnia konfigurację, inicjalizację, pojedynczy tick i opcjonalną pętlę wywołań. Pliki descriptora i binding należy wcześniej przygotować poleceniami `schedule`/`binding` albo SDK. Target odczytuje się z istniejącego Store:

```bash
python -m uritime_urt autodo identity --autodo-db state/autodo.sqlite
```

W następnym poleceniu `--target-id` musi zawierać rzeczywistą wartość `target_id` z poprzedniego wyniku. Poniższy tekst z nawiasami jest miejscem do jej wstawienia, nie tożsamością przykładowej działającej bazy:

```bash
python -m uritime_urt materializer config schedule.json \
  --binding binding.json \
  --id orders-materializer-v1 \
  --target-id 'autodo-store/v1:<UUID>:<generation>' \
  --start 2026-11-18T09:00:00Z \
  --batch-seconds 60 \
  --lookahead-seconds 120 \
  --max-batches 10 \
  --output materializer.json

python -m uritime_urt materializer init \
  --config materializer.json --state state/cursor.sqlite

python -m uritime_urt materializer status --state state/cursor.sqlite

python -m uritime_urt materializer tick \
  --state state/cursor.sqlite --ledger state/deliveries.sqlite \
  --autodo-db state/autodo.sqlite --owner scheduler-1 \
  --now 2026-11-18T09:00:00Z
```

Datę początkową trzeba wybrać świadomie: kursor nie przeskakuje automatycznie do bieżącej chwili. Dla descriptorów relative komenda `config` wymaga również `--registry` ze zmaterializowaną, niezmienną kotwicą. Jej wartość trafia do konfiguracji, więc późniejsze tyki nie czytają zmiennego „now” jako kotwicy.

Pętla CLI wywołuje skończone `tick`; rdzeń biblioteki nie ma nieskończonej pętli:

```bash
python -m uritime_urt materializer run \
  --state state/cursor.sqlite --ledger state/deliveries.sqlite \
  --autodo-db state/autodo.sqlite --owner scheduler-1 \
  --poll-seconds 2 --max-ticks 5
```

`run` pobiera aktualny czas w warstwie CLI i emituje jeden wynik JSON na linię. `--max-ticks` ogranicza liczbę wywołań; SIGINT/SIGTERM kończy pętlę między wywołaniami. Błąd, np. `delivery_unconfirmed`, nie jest ignorowany. W produkcji nadzór nad procesem i wybór sposobu restartu należą do operatora.

## Wyznaczanie kolejnej partii

Partia ma zakres półotwarty `[after,before)`. Nowy `after` jest równy zapisanemu kursorowi. Granice okresowe wynikają zawsze z `start + k*batch_seconds`; nie są liczone ponownie od ostatniego częściowego zakresu. Koniec nowej partii jest mniejszą z dwóch wartości:

1. Następna granica okresowa względem pierwotnego startu.
2. `now + lookahead_seconds`.

Dlatego nie trzeba czekać na pełną minutę, aby obsłużyć pierwsze 25 sekund. Przykład dla startu 09:00 i `batch_seconds=60`, bez lookahead:

| Obserwacja | Przetwarzany zakres |
|---|---|
| 09:00:25 | `[09:00:00,09:00:25)` |
| 09:01:15, pierwsza partia | `[09:00:25,09:01:00)` |
| 09:01:15, druga partia | `[09:01:00,09:01:15)` |

Wystąpienie dokładnie na `before` pozostaje dla kolejnego zakresu. Przy `lookahead_seconds=0` wystąpienie dokładnie w `now` zostanie zatem uwzględnione dopiero, gdy następna obserwacja przesunie koniec horyzontu. Dodatni lookahead pozwala przekazać przyszłe cele wcześniej; ich `not_before` pozostaje oryginalnym terminem.

Pusta partia jest poprawna i przesuwa kursor po potwierdzeniu pustego zbioru. Dzięki temu brak wystąpień w części harmonogramu nie zatrzymuje postępu. Gwałtowny skok zegara do przodu nie powoduje nieograniczonego catch-up: `tick` kończy najwyżej `max_batches` partii. Powtarzanie tej samej obserwacji po osiągnięciu końca daje zero nowych partii. Cofnięcie zegara nigdy nie cofa kursora.

## Trwałość i restart

Przebieg jednej partii jest następujący:

1. Sprawdzenie konfiguracji, targetu, horyzontu i budżetu planu.
2. Transakcja SQLite: claim, nowy numer fence, zapis dokładnych granic i identyfikatorów oczekiwanych celów.
3. Wywołanie `DeliveryLedger.materialize` bez otwartej transakcji zapisu w bazie kursora.
4. Kontrola kompletności odpowiedzi: wszystkie oczekiwane wystąpienia, niezmienione okna i target, poprawne pokwitowania lub jawne terminalne pominięcia.
5. Druga transakcja SQLite: weryfikacja nadal ważnej dzierżawy i fence, oznaczenie partii jako zakończonej oraz porównawcza aktualizacja kursora.

Te dwa magazyny nie mają wspólnej transakcji. Trwały ledger oraz powtarzalne identyfikatory celów pozwalają uzgodnić przerwanie między krokami 3 i 5.

| Miejsce przerwania | Stan po restarcie | Działanie |
|---|---|---|
| Przed wywołaniem ledgera | Partia zapisana, kursor bez zmian | Powtórzenie tego samego zakresu po wygaśnięciu dzierżawy |
| Przed przyjęciem celu przez odbiorcę | W ledgerze może być `unconfirmed` | Readback, a następnie dopuszczone przez aktualną politykę ponowienie |
| Po przyjęciu celu, przed odebraniem odpowiedzi | Odbiorca może mieć cel, ledger nie ma ACK | Readback po niezmiennym ID; bez tworzenia nowego logicznego celu |
| Po ACK ledgera, przed zatwierdzeniem kursora | Ledger ma komplet pokwitowań, partia nadal pending | Weryfikacja terminalnych pokwitowań i domknięcie kursora |
| Niepewny efekt po wygaśnięciu okna | Nie ma dowodu bezpiecznego nowego przyjęcia | `delivery_unconfirmed`; kursor pozostaje w miejscu |

Ostatni z przypadków wymaga uzgodnienia wyniku, a nie zgadywania. Materializator nie interpretuje samego braku odpowiedzi jako dowodu, że cel nie powstał.

### Potwierdzona partia a bieżąca polityka

Restart używa oryginalnego `first_now` wyłącznie do odtworzenia zestawu tożsamości oczekiwanych w zapisanej partii. Następnie wykonuje ograniczony `DeliveryLedger.verified_delivery_snapshot` dla tych ID. W tym samym spójnym odczycie ledger sprawdza pełny zamrożony binding i jego digest, descriptor, kontekst kotwic i jego digest oraz target. Samo dopasowanie ID lub wewnętrzna zgodność pokwitowania nie zastępują tego dowodu. Brak zapisanego bindingu oznacza powrót do zwykłego `materialize`; nie jest dowodem ukończenia nawet pustej partii.

Gdy zakres konfiguracji jest zgodny i **wszystkie** rekordy są terminalne, materializator sprawdza pokwitowania, a gdy plan ma specyfikację — również jej digest, i może domknąć kursor bez nowego dispatchu. Wynik partii zawiera wtedy `terminal_replay=true`. Zmieniony binding pod tym samym ID lub zmieniona kotwica są odrzucane przy każdej próbie, także wtedy, gdy nowy horyzont nie zawiera żadnego wystąpienia.

To istotne po długiej przerwie: wcześniej przekazane przyszłe cele nie mogą zostać zablokowane nowym `catch_up_limit` wyłącznie dlatego, że teraz są spóźnione. Istniejące ACK są dowodem już zakończonego przekazania. Jeśli choć jeden rekord jest brakujący, pending albo unconfirmed, używany jest bieżący `now` i zwykła polityka ledgera. Mechanizm nie obchodzi wygaśnięcia okien ani limitów rzeczywistego nowego dostarczania.

Za terminalne uznawane są tylko:

- `acknowledged` z pokwitowaniem zgodnym z ID, hashem zamrożonej specyfikacji i targetem.
- `not_submitted` z decyzją `expired`, `skipped` albo `coalesced`.

Sam napis `complete`, liczba rekordów ani niepełna odpowiedź nie wystarczą do przesunięcia kursora.

## Dzierżawa, fence i konkurencja

Każde przejęcie partii zwiększa trwały licznik fence. Worker o starszym numerze nie może zatwierdzić kursora ani zwolnić dzierżawy nowego właściciela. Ten warunek jest sprawdzany w transakcji zapisu i w porównawczej aktualizacji stanu.

SQLite nie pozostaje zablokowane podczas wywołania odbiorcy. Dzięki temu drugi worker może odzyskać partię po wygaśnięciu dzierżawy, nawet jeśli pierwszy nadal czeka na odpowiedź. Wrapper odbiorcy sprawdza dzierżawę przed każdym `create_goal` i `get_goal`; sprawdza też tożsamość odbiorcy przed i po wywołaniu.

Nie da się cofnąć wywołania już będącego w toku. Po przejęciu partii oba procesy mogą zobaczyć odpowiedź dla tego samego celu. Odbiorca musi deduplikować po **niezmiennym goal ID i identycznej specyfikacji**. Fence chroni kursor URT, a nie stan dowolnego zewnętrznego systemu. To idempotentne przekazywanie, bez deklaracji globalnego exactly-once.

Dzierżawa zaczyna się od jawnego UTC `now`, a podczas tick używany jest dodatkowo upływ czasu monotonicznego, aby długie wywołanie nie mogło zatwierdzić kursora po upływie lease. Czas planowanego horyzontu pozostaje stały przez cały tick. Ponowne otwarcie po awarii ocenia termin dzierżawy względem kolejnego jawnego UTC `now`; cofnięty zegar może opóźnić przejęcie. Nie powoduje wymuszonego cofnięcia lub przeskoku kursora.

Oczekiwany czas pojedynczej partii powinien mieścić się w `lease_seconds`. V1 nie prowadzi osobnego wątku heartbeat. Zbyt krótka dzierżawa może dawać bezpieczne, ale powtarzające się odmowy `materializer_lease_lost`; rozmiar partii i lease należy dobrać przed zamrożeniem konfiguracji.

## Status i błędy

`status()` zwraca między innymi `config_digest`, `target_id`, `cursor`, liczbę zakończonych partii, `active_batch`, `lease`, `fence`, `ledger_path` i `last_error`. `active_batch` zawiera zapisane `after`/`before`, liczbę oczekiwanych celów oraz `first_now`. Status jest odczytem i nie tworzy brakującego pliku.

Udany `tick` zwraca `completed_batches` dla tego wywołania, `cursor`, `results`, końcowy `status` i `stop_reason`:

| `stop_reason` | Znaczenie |
|---|---|
| `caught_up` | Kursor osiągnął dopuszczalny horyzont albo wyprzedza go wskutek cofnięcia obserwowanego zegara |
| `max_batches` | Wyczerpano skończony limit pracy; kolejny tick może kontynuować |
| `busy` | Inny claim jest nadal ważny albo wygrał równoległą zmianę stanu |
| `waiting_clock` | Zapisana partia wykracza poza obecne `now+lookahead`; jej zakres nie zostaje zmieniony |

`materializer_lease_lost`, `delivery_unconfirmed`, `target_conflict`, `materializer_ledger_conflict` oraz błędy planu są typowanymi wyjątkami. Zwykły wyjątek podczas dostarczania zapisuje diagnostykę i zwalnia tylko własną, nadal zgodną dzierżawę; zakres partii pozostaje trwały. Nagłe przerwanie procesu zostawia dzierżawę do wygaśnięcia.

Baza stanu ma własny kind i wersję schematu. Inicjalizacja rezerwuje nowy plik atomowo i sprawdza schemat przed DDL; istniejąca obca baza nie zostaje adoptowana. Odczyty i transakcje zapisu ponownie sprawdzają wersję. Nie ma automatycznej migracji nieznanego schematu.

## Granice i weryfikacja

Materializator nie zmienia błędnej konfiguracji po cichu. Jeśli `limit`, `max_scan` albo `max_catch_up` nie wystarczą na nowy zakres, zgłasza błąd i zachowuje kursor. Należy dobrać `batch_seconds` i limity do gęstości harmonogramu. Wzrost audytu SQLite w długotrwałej pracy nie jest ograniczony liczbą ticków; polityka retencji lub archiwizacji jest poza V1.

Po zmianie tożsamości Store potrzebny jest jawny przepływ migracji. `DeliveryLedger.upgrade_target` weryfikuje stare pokwitowania przez readback i zapisuje zmianę targetu z zachowaniem pochodzenia. Ścisły test materializatora akceptuje odtworzenie dawniej potwierdzonego celu po takiej migracji; nie akceptuje samej podmiany ścieżki lub UUID.

Weryfikacja modułu:

```bash
PYTHONPATH=src python -m unittest discover -s tests -p test_materializer.py -v
```

Zestaw regresji obejmuje kontrolowane awarie przed ledgerem, przed i po target commit, po ledger ACK przed cursor commit, utratę lease, równoległe przejęcie, skoki zegara, częściowe i puste horyzonty, niekompletne pokwitowania, blokadę unknown effect po expiry, zamrożenie konfiguracji oraz obce/uszkodzone bazy. Dodatkowe przypadki sprawdzają dwukrotne odrzucenie zmienionego bindingu pod tym samym ID (zarówno danych wejściowych, jak i samej polityki) oraz zmienioną kotwicę relative, która daje pusty nowy plan. Osobny test łączy rzeczywisty `DeliveryLedger`, jawny upgrade legacy target do UUID i późniejszy replay przez materializator. Odbiorcy w tych testach są deterministycznymi, idempotentnymi fixture'ami; nie jest to benchmark produkcyjny ani test wykonania celów przez worker.
