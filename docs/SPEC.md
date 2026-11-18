# URT v1 — specyfikacja robocza adresowania czasu

**Status:** normatywny projekt roboczy profilu URT v1, opisujący niezmieniony rdzeń temporalny bibliotek `uritime-urt` 0.1.0 i 0.2.0.  
**Data:** 18 listopada 2026 r.  
**Zakres:** deskryptory czasu, ich tożsamość i rozwiązywanie, wystąpienia, powiązania zasobów oraz relacje przedziałów.

URT jest **eksperymentalnym profilem URI**. Dokument nie jest standardem IETF/W3C ani rejestracją IANA. W sprawdzonych rejestrach nie znaleziono schematu `urt`; nie dowodzi to światowej nowości nazwy. Skrót URT występował jako *Uniform Resource Terms* w [wygasłym indywidualnym projekcie IETF](https://datatracker.ietf.org/doc/draft-pstickler-uri-taxonomy/). Ewentualna przyszła rejestracja jest osobnym procesem według [RFC 7595](https://www.rfc-editor.org/rfc/rfc7595.html).

Słowa **MUSI**, **NIE MOŻE** i **MOŻE** wyrażają odpowiednio wymaganie, zakaz i dopuszczalną możliwość **tego profilu**. Przykłady i opis granic nie rozszerzają obsługiwanej składni. Zgodność z URT v1 nie oznacza pełnej zgodności parsera z iCalendar, RDF/OWL ani wszystkimi wariantami RFC 3339/9557.

## 1. Model i rozdzielenie odpowiedzialności

Deskryptor odpowiada na pytanie „jaki czas lub zbiór terminów opisujemy?”. Referencja identyfikuje znormalizowany deskryptor. Wystąpienie wskazuje jeden wynik rozwiązania deskryptora. Powiązanie zadania określa osobno, co odbiorca ma zrobić z wystąpieniem.

Implementacja NIE MOŻE uznawać posiadania URI za uprawnienie do uruchomienia zadania. Parsowanie, normalizacja, porównanie i rozwinięcie deskryptora NIE MOGĄ wykonywać operacji biznesowej ani automatycznie pobierać danych przez sieć. Jawne zapisanie do lokalnego rejestru jest odrębną operacją.

Rdzeń obsługuje dokładnie pięć rodzajów deskryptorów:

| `kind` | Znaczenie |
|---|---|
| `instant` | Jeden rozstrzygnięty moment. |
| `interval` | Skończony, niepusty przedział `[start,end)`. |
| `relative` | Jawny anchor i przesunięcie w sekundach. |
| `rate` | Ciąg momentów o stałym odstępie upływającego czasu. |
| `schedule` | Ograniczony profil reguły kalendarzowej ze strefą i przypiętymi danymi tzdb. |

Occurrence, powiązanie zasobu i binding zadania NIE SĄ dodatkowymi rodzajami deskryptora.

## 2. Dokument JSON i walidacja

Deskryptor MUSI być obiektem JSON z polami `"urt":"1"` oraz `kind`. Klucze MUSZĄ być napisami. Obiekty modelu są zamknięte: brak wymaganego pola, nieznany rodzaj lub dodatkowe pole MUSZĄ spowodować odmowę. Pola wykonawcze, takie jak komenda, connector, grant albo polityka misfire, NIE MOGĄ być dodawane do deskryptora czasu.

Przy odczycie tekstu implementacja MUSI odrzucać duplikaty kluczy przed zbudowaniem obiektu, nieprawidłowy UTF-8/Unicode oraz NaN/Infinity. Nie dopuszcza się cichego „ostatni klucz wygrywa”. Używana implementacja JCS odrzuca całkowite liczby poza zakresem `[-9007199254740991,9007199254740991]`. Pola licznikowe MUSZĄ mieć dokładny typ całkowity; wartości logiczne i wejściowe `1.0` nie zastępują `1` w API referencyjnym.

[JSON Schema draft 2020-12](../src/uritime_urt/schemas/descriptor-v1.schema.json) opisuje strukturę wejścia. **Jego pozytywny wynik nie wystarcza do uznania deskryptora za poprawny.** Implementacja MUSI dodatkowo sprawdzić daty, kolejność końców, reguły strefowe, duration i RRULE. Wzorce dat w schemacie sprawdzają kształt. Schemat nie ustanawia uprawnienia do wykonania.

Normalizacja MUSI:

1. zweryfikować zamknięty model i jego ograniczenia;
2. sprowadzić rozwiązane timestampy do kanonicznego UTC;
3. sprowadzić duration do całkowitych sekund;
4. uporządkować obsługiwany RRULE i jawnie ustalić jego wartości domyślne;
5. posortować EXDATE chronologicznie, usunąć powtórzenia tego samego momentu i pominąć pustą listę.

Normalizacja NIE MUSI rozstrzygać ogólnej równoważności wszystkich harmonogramów. Dwa różne deskryptory mogą generować ten sam skończony zbiór terminów i nadal mieć różne referencje. Nazwy aliasów stref oraz klucze anchorów nie są automatycznie utożsamiane.

## 3. Kanonizacja i referencja zawartości

Niech `N(D)` oznacza znormalizowany deskryptor, `J(X)` — bajty UTF-8 według [RFC 8785 JCS](https://www.rfc-editor.org/rfc/rfc8785.html), a `H(X)` — małe szesnastkowe SHA-256 bajtów `J(X)`.

Referencja zawartości MUSI mieć postać:

```text
urt:v1:sha256:H(N(D))
```

W powyższym zapisie `H(N(D))` jest metazmienną zastępowaną 64 znakami `[0-9a-f]`. Skrót obejmuje cały normalny dokument, włącznie z `urt`, `kind` i — dla kalendarza — `tzdb`.

Implementacja referencyjna używa przypiętego pakietu `rfc8785==0.1.4`. JCS zachowuje Unicode bez dodatkowej normalizacji znaków, definiuje serializację liczb i porządek kluczy. NIE MOŻNA zastąpić go dowolnym wariantem `json.dumps(sort_keys=True)`. Normalizacja czasu zachodzi przed JCS. SHA-256 identyfikuje treść; nie jest podpisem, dowodem pochodzenia ani kontrolą dostępu.

Dla dokumentu:

```json
{"urt":"1","kind":"instant","at":"2026-11-18T12:00:00Z"}
```

referencja wynosi:

```text
urt:v1:sha256:8e7e0029833538b44577f596c9a7f28f92bd7d8f669e21e6e397021f6300b875
```

Tożsamość innych protokołów, np. kontrolna suma specyfikacji odbiorcy zadania, nie jest automatycznie objęta tym algorytmem.

## 4. Formy URI

Poniższa notacja opisuje formy; elementy w nawiasach kątowych są metazmiennymi:

```text
urt:v1:sha256:<64lowerhex>
urt:v1:instant:<canonical-UTC>
urt:v1:interval:<canonical-UTC>/<canonical-UTC>
urt:v1:json:<unpadded-base64url>
urt:v1:occurrence:<64lowerhex>
```

Producent MUSI emitować `urt:` małymi literami. Odbiorca referencyjny rozpoznaje sam schemat bez rozróżnienia wielkości liter; `v1`, nazwy form i pozostały payload są rozróżniane. Jest to profil mieszczący się w ogólnej składni [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html), bez authority, query i fragmentu. Nie ustanawia przestrzeni `urn:urt:`; nazewnictwo URN i rejestrację jego przestrzeni określa osobno [RFC 8141](https://www.rfc-editor.org/rfc/rfc8141.html).

### 4.1. Inline i odczyt

`instant` zawiera kanoniczny timestamp UTC. `interval` zawiera dokładnie dwa takie timestampy rozdzielone ukośnikiem. Producent referencyjny stosuje te krótkie formy dla odpowiednich rodzajów; dla pozostałych stosuje `json`.

Payload `json` MUSI być generowany jako nieuzupełniony paddingiem base64url bajtów `J(N(D))`. Alfabet określa [RFC 4648](https://www.rfc-editor.org/rfc/rfc4648.html): litery ASCII, cyfry, `-` i `_`. Znaki `=`, znaki spoza alfabetu i niekanoniczne bity końcowe MUSZĄ być odrzucone. Brak paddingu jest jawną regułą URT.

Odbiorca referencyjny dopuszcza w formach inline prawidłowe wejściowe timestampy z offsetem oraz nieznormalizowany, poprawny dokument JSON w base64url, po czym je normalizuje. **Tożsamość MUSI wynikać z normalnego dokumentu, a nie z dosłownego wejściowego URI.** Producent nie powinien powielać tych wariantów wejściowych.

Parser URT NIE MOŻE stosować dekodowania formularzy, cichego usuwania białych znaków ani wielokrotnego percent-decodingu. Wersja v1 odrzuca `%`, query, fragmenty, spacje, backslash i surowe nawiasy strefy. Adnotacje RFC 9557 mogą być przetworzone w dokumencie JSON; nie są surową składnią URI inline.

### 4.2. Rozwiązywanie referencji

Referencja `sha256` wymaga jawnie podanego lokalnego rejestru lub dostarczonego dokumentu. Odbiorca MUSI ponownie znormalizować pobraną treść i porównać jej skrót z referencją. Brak treści albo niezgodność MUSZĄ dawać błąd. Nie przewiduje się automatycznego fallbacku HTTP.

`occurrence` jest identyfikatorem wyniku, opisanym w sekcji 8. **`parse_uri` w wersji 0.1.0 nie rozwiązuje go do deskryptora** i zwraca błąd dla tej formy. Osobne przechowanie rekordu wystąpienia jest obowiązkiem warstwy używającej identyfikatora.

## 5. Timestampy i duration

### 5.1. Timestamp

Wejście MUSI mieć format:

```text
YYYY-MM-DDTHH:MM:SS[.ffffff](Z|+HH:MM|-HH:MM)[opcjonalna-adnotacja-strefy]
```

Notacja nawiasowa powyżej opisuje opcjonalność, a nie dosłowne znaki. Rok ma cztery cyfry; `T` i `Z` są wielkie. Ułamek, jeśli występuje, ma 1–6 cyfr. Precyzja wynosi **1 mikrosekundę**. Rok i moment po konwersji do UTC MUSZĄ mieścić się w zakresie 1–9999. Data i pola zegara MUSZĄ być rzeczywiście poprawne.

Postać kanoniczna MUSI używać UTC i `Z`. Zerowy ułamek jest pomijany, a pozostałe ułamki tracą końcowe zera. Przykład: `13:00:00.100000+01:00` normalizuje się do `12:00:00.1Z` tego samego dnia, o ile konwersja nie zmienia daty.

Wersja v1 odrzuca sekundy przestępne `:60`, godzinę 24, `-00:00`, brak offsetu i większą precyzję. To jawne ograniczenia względem [RFC 3339](https://www.rfc-editor.org/rfc/rfc3339.html). Rdzeń korzysta z arytmetyki UTC/POSIX bez reprezentacji sekund przestępnych; nie implementuje TAI ani korekty leap smear.

### 5.2. Podzbiór RFC 9557

Dozwolona jest jedna adnotacja `[IANA/Zone]` lub `[!IANA/Zone]`, np. `[Europe/Warsaw]`. Strefa MUSI istnieć w przypiętych danych. Inne adnotacje i kalendarze są odrzucane.

Numeryczny offset i lokalny odczyt MUSZĄ zgadzać się z tą strefą dla rozwiązanego momentu. Zgodnie z aktualizacją w [RFC 9557](https://www.rfc-editor.org/rfc/rfc9557.html), `Z` określa moment UTC bez twierdzenia o lokalnym offsecie. Dlatego `2026-07-08T12:00:00Z[Europe/Warsaw]` jest dopuszczalne, a `2026-07-08T12:00:00+00:00[Europe/Warsaw]` jest sprzeczne z danymi strefy.

Po pomyślnej walidacji instant zachowuje moment UTC. Adnotacja wejściowa nie tworzy osobnej tożsamości instant. Intencja strefowa harmonogramu jest zachowywana w jego polach `tzid` i `tzdb`.

### 5.3. Duration

Obsługiwany profil to `PT` oraz przynajmniej jeden składnik całkowity: godziny `H`, minuty `M`, sekundy `S`, w tej kolejności. Ich sumę wyznacza `3600×H + 60×M + S`. Normalna postać wynosi `PT<n>S`, ewentualnie z jednym minusem przed `PT`.

Bezwzględna suma nie może przekraczać 315 576 000 sekund. Ujemne duration jest dopuszczalne wyłącznie tam, gdzie wskazano to w modelu. `-PT0S` normalizuje się do `PT0S`. Dni kalendarzowe, miesiące, lata, tygodnie i ułamkowe duration są odrzucane. `PT86400S` nie oznacza „następnego dnia o tej samej lokalnej godzinie”.

## 6. Pięć rodzajów deskryptorów

Wszystkie pola niewymienione w tej sekcji są zabronione, poza wspólnymi `urt` i `kind`.

### 6.1. Instant

Wymagane pole: `at`, timestamp. Znormalizowany dokument określa jeden moment. Różne poprawne offsety wskazujące ten sam moment MUSZĄ dawać tę samą postać normalną i referencję instant.

### 6.2. Interval

Wymagane pola: `start`, `end`, timestampy. MUSI zachodzić `start < end` po konwersji do UTC. Początek należy do przedziału, koniec nie należy. Przedział zerowy NIE JEST alternatywnym zapisem instant.

### 6.3. Relative

Wymagane pola: `anchor`, `offset`. Offset jest signed duration. Anchor jest ograniczonym absolutnym identyfikatorem ASCII, z prefiksem schematu i bez białych znaków. Zapis procentowy musi mieć poprawne pary hex; znaki niedozwolone przez profil identyfikatora są odrzucane. Walidacja klucza nie potwierdza rejestracji jego przestrzeni, istnienia zasobu ani poprawności całego protokołu wskazanego schematem.

Rozwiązanie MUSI pobrać jawnie dostarczony moment anchora i dodać offset. Brak anchora jest błędem. NIE MOŻNA zastąpić go aktualnym zegarem. Pod tym samym kluczem aplikacja MUSI zachować ten sam moment odniesienia; zmienione zdarzenie wymaga nowego identyfikatora.

Lokalny rejestr wymusza niezmienność zapisanego momentu i evidence. SDK przyjmujące zwykłą mapę nie zapewnia historii tej mapy — caller MUSI zachować jej niezmienność. Referencja relative identyfikuje wyrażenie; identyfikator occurrence dodatkowo obejmuje jego rozstrzygnięty wynik.

### 6.4. Rate

Wymagane pola: `start`, `every`. Opcjonalne: `count`, `until`, `exdates`.

`every` MUSI być dodatnim duration. Kandydat o indeksie `i ≥ 0` ma termin `start + i × every`. `count`, jeśli podany, ogranicza indeksy do `0…count−1`. `until` jest włączające i NIE MOŻE poprzedzać `start`. `count` i `until` NIE MOGĄ współistnieć. Brak obu oznacza regułę bez końca w deskryptorze, ale NIE zezwala na nieograniczone wyliczanie.

EXDATE usuwa wskazane momenty po wyznaczeniu kandydatów. Usunięte wystąpienie nie jest zastępowane kolejnym w celu „uzupełnienia” COUNT.

### 6.5. Schedule

Wymagane pola: `dtstart`, `tzid`, `tzdb`, `rrule`. Opcjonalne: `exdates`.

`dtstart` MUSI mieć postać lokalną `YYYY-MM-DDTHH:MM:SS`, bez offsetu i ułamka. `tzid` wskazuje istniejący względny klucz strefy, bez pustych segmentów, `.` i `..`. `tzdb` jest zamkniętym obiektem z dokładnie `iana` i `sha256`: wersją IANA oraz skrótem rzeczywiście załadowanych bajtów TZif.

Dane MUSZĄ pochodzić z przypiętego źródła, a metadata MUSI dokładnie odpowiadać temu źródłu. Implementacja 0.1.0 używa `tzdata==2026.6` i bezpośredniego odczytu plików pakietu, bez fallbacku do systemowego TZPATH. Niezgodność jest błędem wymagającym jawnej migracji. Sam napis z numerem wersji nie jest wystarczający.

Przykład odpowiadający temu pakietowi:

```json
{
  "urt": "1",
  "kind": "schedule",
  "dtstart": "2026-11-19T09:00:00",
  "tzid": "Europe/Warsaw",
  "tzdb": {
    "iana": "2026f",
    "sha256": "e88f5a51f168157a41ac2dd8a4ee0e9a879419c84c6122b4771b1a2a33d93a4c"
  },
  "rrule": "FREQ=DAILY;INTERVAL=1;COUNT=3"
}
```

Kod tworzący nowy harmonogram powinien pobierać metadata przez `zone_metadata` lub `make_schedule`, zamiast przepisywać wartość z przykładu. Zmiany [IANA tzdb](https://www.iana.org/time-zones) nie mogą po cichu przepisywać wcześniejszych deskryptorów i zapisów wykonania.

## 7. Profil kalendarzowy

Reguły opierają się na [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545.html), z poniższym zamkniętym zakresem. Parser MUSI odrzucać pola nieobsługiwane i powtórzone klucze, zamiast je ignorować.

| Część RRULE | Reguła URT v1 |
|---|---|
| `FREQ` | Wymagane: DAILY, WEEKLY albo MONTHLY. |
| `INTERVAL` | 1–10 000; domyślnie 1. |
| `BYDAY` | Wyłącznie WEEKLY, dni MO…SU bez ordinali. Domyślnie dzień tygodnia DTSTART. |
| `BYMONTHDAY` | Wyłącznie MONTHLY, liczby −31…−1 lub 1…31. Domyślnie dzień miesiąca DTSTART. |
| `WKST` | Wyłącznie wartość MO. Dla WEEKLY jawnie obecna w normie; dla innych częstotliwości pomijana w normie. |
| `COUNT` | 1–100 000; liczy poprawne wystąpienia przed EXDATE i filtrem zapytania. |
| `UNTIL` | Włączający moment UTC w podstawowej postaci `YYYYMMDDTHHMMSSZ`; bez ułamka. Nie może poprzedzać rozwiązanego DTSTART. |

COUNT i UNTIL wykluczają się. Wielkość liter wejściowego RRULE nie zmienia znaczenia; norma używa wielkich liter. Selektory są deduplikowane i sortowane: dni tygodnia MO…SU, dni miesiąca numerycznie. DTSTART MUSI pasować do wybranego BYDAY/BYMONTHDAY.

Kolejność części w normalnym RRULE to: FREQ, INTERVAL, BYDAY i WKST dla WEEKLY albo BYMONTHDAY dla MONTHLY, następnie COUNT lub UNTIL, jeśli istnieje.

Nieistniejący początkowy lokalny DTSTART MUSI być odrzucony. Dla niejednoznacznego DTSTART wybierany jest wcześniejszy moment UTC. Generowane nieistniejące daty i luki DST są pomijane bez zużycia COUNT; fold wybiera tylko wcześniejsze wystąpienie. Aliasy BYMONTHDAY wskazujące ten sam dzień dają jednego kandydata.

Przesuwanie luk do przodu, oba wystąpienia fold, YEARLY/HOURLY i pozostałe części RRULE nie należą do profilu. Nie obsługuje się całych plików ICS, RDATE ani obiektów VEVENT/VTIMEZONE. Jawne odrzucenie początkowej luki jest ograniczeniem URT, a nie deklaracją pełnego zachowania samodzielnego DATE-TIME w iCalendar.

## 8. Rozwijanie i tożsamość occurrence

Publiczne rozwinięcie MUSI przyjmować jawne `after` i `before`, z `after < before`, jako momenty ze strefą. Wybiera wyłącznie wystąpienia spełniające `after ≤ due < before`. Nawet włączające UNTIL nie znosi wyłączającej granicy `before`.

Dla interval terminem `due` jest `start`, a `end` zachowuje oryginalny koniec. **Przedział rozpoczęty przed `after` nie jest zwracany tylko dlatego, że nadal trwa.** Rozwinięcie nie przycina końców; sprawdzanie przynależności momentu jest osobną operacją `contains`.

Rekord occurrence zawiera:

| Pole | Znaczenie |
|---|---|
| `reference` | Referencja znormalizowanego deskryptora. |
| `occurrence_id` | Tożsamość wyliczona poniżej. |
| `due` | Kanoniczny moment UTC. |
| `end` | Kanoniczny koniec interval; w innych rodzajach `null`. |
| `nominal` | Lokalny termin schedule przed konwersją do UTC; poza schedule `null`. |
| `ordinal` | Indeks rate; indeks poprawnego kandydata schedule z COUNT; dla schedule bez COUNT `null`; dla pojedynczych wartości 0. |

Indeks jest zerowy i liczony przed EXDATE. `nominal` oraz `ordinal` są informacją diagnostyczną i NIE wchodzą do poniższego skrótu:

```json
{
  "schema": "urt.occurrence/v1",
  "reference": "<referencja deskryptora>",
  "due": "<kanoniczny termin UTC>",
  "end": null
}
```

Dla interval `end` jest napisem. `occurrence_id` MUSI być `"urt:v1:occurrence:" + H(powyższy obiekt)`. Wystąpienie nie zależy od rzeczywistego czasu wywołania, wysłania ani numeru próby. Zmiana deskryptora, rozwiązanego terminu lub końca zmienia jego tożsamość.

Dla instant z sekcji 3 identyfikator wynosi:

```text
urt:v1:occurrence:209a2277beee846240fb71bc8033f1598663f458b3081825ca271e07f6507f85
```

Rozwinięcie MUSI respektować limit wyników i pracy. Przekroczenie budżetu MUSI dać błąd, bez zwracania częściowej listy jako kompletnego wyniku. Filtr horyzontu NIE MOŻE restartować COUNT. Wykluczone i niepoprawne kandydaty nadal mogą zużywać budżet obliczeniowy.

`contains(interval,t)` stosuje `start ≤ t < end`; dla innych rodzajów sprawdza wystąpienie dokładnie w `t`, nie w potencjalnym oknie wykonania. Wersja 0.1.0 może zgłosić `time_overflow` dla membership nieprzedziałowego przy najwyższym reprezentowalnym momencie, ponieważ kontrola wymaga następnego mikrosekundowego punktu.

## 9. Trzynaście relacji przedziałów

`relate(A,B)` przyjmuje wyłącznie dwa znormalizowane, niepuste interval. Niech `A=[a,b)`, `B=[c,d)`. Wynik MUSI odpowiadać dokładnie jednemu wierszowi:

| Wynik | Warunek |
|---|---|
| `before` | `b < c` |
| `meets` | `b = c` |
| `overlaps` | `a < c < b < d` |
| `starts` | `a = c` oraz `b < d` |
| `during` | `c < a < b < d` |
| `finishes` | `c < a` oraz `b = d` |
| `equals` | `a = c` oraz `b = d` |
| `finished_by` | `a < c` oraz `b = d` |
| `contains` | `a < c < d < b` |
| `started_by` | `a = c` oraz `b > d` |
| `overlapped_by` | `c < a < d < b` |
| `met_by` | `a = d` |
| `after` | `a > d` |

Jest to rachunek podstawowych relacji Allena, omawiany także w [W3C OWL-Time](https://www.w3.org/TR/2017/REC-owl-time-20171019/#topology). URT nie implementuje przez to parsera OWL. Przy półotwartych przedziałach `meets` oznacza stykanie granic bez wspólnego momentu należącego do obu zbiorów. Wynik `contains` w tabeli jest relacją dwóch przedziałów, odrębną od funkcji przynależności punktu o tej samej nazwie.

## 10. Powiązanie zasobu z czasem

`bind_resource(resource, document, relation=...)` tworzy zamknięty rekord:

```json
{
  "schema": "urt.resource-time/v1",
  "resource": "https://example.invalid/orders/42",
  "when": "urt:v1:sha256:8e7e0029833538b44577f596c9a7f28f92bd7d8f669e21e6e397021f6300b875",
  "relation": "observed_at"
}
```

`resource` korzysta z tego samego ograniczonego profilu identyfikatora co anchor. `when` MUSI wskazywać znormalizowany deskryptor. Dozwolone pary:

| Relacja | Rodzaje czasu |
|---|---|
| `observed_at` | instant, relative |
| `valid_during` | interval |
| `available_during` | interval |
| `scheduled_for` | instant, relative, interval, rate, schedule |

Domyślna relacja to `observed_at`. Nieznana relacja lub niedozwolony rodzaj MUSZĄ być odrzucone.

Rekord jest deklaracją metadanych. Nie dowodzi obserwacji, dostępności ani wykonania; nie pobiera zasobu i nie zakłada istnienia wskazanego URL. Funkcja nie rejestruje automatycznie deskryptora. Aplikacja MUSI osobno zapewnić jego dostępność, jeśli odbiorca ma rozwiązać `when`. Nazwy relacji są lokalnymi nazwami profilu URT, nie deklaracją rejestracji predykatów RDF.

## 11. Rejestr i niezmienność

Lokalny `Registry` przechowuje normalne dokumenty według referencji oraz jawne anchory. Powtórne zapisanie tej samej treści jest idempotentne. Inna treść pod istniejącą referencją albo inny moment/evidence pod istniejącym anchorem MUSZĄ spowodować konflikt.

Odczyt deskryptora MUSI ponownie potwierdzić referencję jego treści. Obsługiwana wersja lokalnego rejestru wynosi 1; nieznana wersja lub obcy format NIE MOGĄ być automatycznie migrowane. Jawny tryb tylko do odczytu nie tworzy brakującego rejestru.

Evidence anchora może być niepustym napisem do 4096 znaków. Jest przechowaną informacją dostarczoną przez aplikację, nie automatycznie zweryfikowanym dowodem ani podpisem.

## 12. Limity i błędy

| Obszar | Limit profilu 0.1.0 |
|---|---|
| Ogólny odczyt JSON | 1 048 576 bajtów UTF-8 |
| Deskryptor liczony przez JCS | 65 536 bajtów |
| URI | 90 000 znaków ASCII |
| Timestamp / duration | 200 / 80 znaków |
| Anchor lub resource | 2048 znaków ASCII |
| tzid / RRULE | 255 / 1024 znaki |
| EXDATE na wejściu | 1024 pozycje |
| COUNT | 1–100 000 |
| Kalendarzowy INTERVAL | 1–10 000 |
| Bezwzględne duration | 315 576 000 sekund |
| Wyniki jednego rozwinięcia | `limit` 1–10 000; domyślnie 100 |
| Praca rozwinięcia | `max_scan` 1–1 000 000; domyślnie 100 000 |

Limity większych kontenerów nie znoszą limitów elementów. Pusta lista wyników może być poprawnym pełnym wynikiem. Błąd walidacji, brak danych albo wyczerpanie budżetu NIE MOGĄ być przedstawione jako pomyślna pusta lista.

Implementacja referencyjna używa `URTError` z kodem i komunikatem. Kody odróżniają m.in. niepoprawny deskryptor, brak anchora/referencji, niezgodność tzdb, konflikt rejestru i przekroczenie limitu. Komunikat opisowy nie jest stabilnym formatem protokołu.

## 13. Granica bindingu i wykonania

Binding zadania jest osobnym protokołem, np. `urt.autodo-binding/v1`. Może wiązać referencję czasu z szablonem celu, oknem przyjęcia oraz polityką misfire. NIE MOŻE dopisywać tych pól do deskryptora ani zmieniać znaczenia jego referencji.

Adapter URT–Autodo kompiluje wystąpienia do jednorazowych celów z `not_before` i `deadline`. Dla interval koniec pochodzi z deskryptora; dla pozostałych z osobnego dodatniego window. Odbiorca może wymagać węższego zakresu/precyzji niż rdzeń; adapter MUSI odmówić stratnej konwersji. Bieżący adapter sprawdza możliwość dokładnego przejścia przez sekundy zmiennoprzecinkowe używane przez Autodo.

Materializacja celu, jego akceptacja, wykonanie operacji oraz weryfikacja skutku to różne zdarzenia. Referencja, occurrence i potwierdzenie lokalnego zapisu NIE MOGĄ być opisane jako dowód wykonania. Rdzeń nie definiuje grantów, protokołu odwołania rozpoczętej operacji, czasu jej ukończenia ani globalnego „dokładnie raz”.

Misfire, idempotencja odbiorcy, trwały ledger, ponawianie po utracie odpowiedzi i przypięcie konkretnego celu dostarczenia należą do adaptera. Własności te wymagają osobnej kwalifikacji. Specyfikacja adresowania nie gwarantuje aktualności zegara, ciągłego działania schedulera, opóźnienia dostarczenia ani obsługi dowolnego konektora.

## 14. Odniesienia i zakres kwalifikacji

Źródła pierwotne i rozróżnienie reuse/new design zestawia [STANDARDS.md](STANDARDS.md); ograniczenia parserów — [COMPATIBILITY.md](COMPATIBILITY.md). W szczególności ten profil:

- korzysta z ogólnej składni URI, a nie ustanawia standardu URL lub przestrzeni URN;
- korzysta z podzbiorów timestampów i iCalendar oraz rzeczywistego JCS;
- nadaje własne reguły tożsamości, wyliczania occurrence i łączenia z zadaniem;
- wymaga sprawdzenia implementacji, nie zastępując go samym schematem JSON.

Zgodność powinna być oceniana oddzielnie dla parsera/normalizatora, rozwijania czasu, rejestru i adaptera. Raport testów MUSI wskazywać faktycznie sprawdzony komponent i wersję; zgodność dokumentu z kodem nie jest potwierdzeniem publikacji, rejestracji ani wdrożenia produkcyjnego.
