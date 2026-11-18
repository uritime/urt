# URT: standardy, granice profilu i semantyka wykonania

Stan rozpoznania: **18 listopada 2026 r.** Dokument oddziela wymagania źródeł od decyzji projektowych URT. Powstał na podstawie oficjalnych RFC, rejestrów IANA, W3C i Library of Congress. Jest uzasadnieniem eksperymentalnego profilu oraz listą kryteriów jego kwalifikacji. Badanie nie obejmowało implementacji, uruchomienia schedulera ani rejestracji standardu.

**Rekomendacja:** budować URT jako wersjonowany adres i opis czasu, korzystający z istniejących formatów. Powiązanie z zadaniem powinno być osobnym, jawnym dokumentem. Rozpoznanie adresu nie może wykonywać operacji ani przyznawać uprawnień.

## 1. Nazwa i status

W sprawdzonym [rejestrze schematów URI IANA](https://www.iana.org/assignments/uri-schemes/uri-schemes.xhtml) nie znaleziono dokładnego wpisu `urt`. Brak wpisu potwierdza pobrany CSV. Nie znaleziono też takiej przestrzeni w [rejestrze URN](https://www.iana.org/assignments/urn-namespaces/urn-namespaces.xhtml). To obserwacja rejestrów, a nie dowód światowej nowości, wolnego znaku towarowego lub braku prywatnych wdrożeń. HTML rejestru URI podawał aktualizację 17 listopada, a nagłówek CSV — 13 listopada; oba źródła nie zawierały tego schematu.

Sam skrót ma historię: w [indywidualnym projekcie IETF z 2002 r.](https://datatracker.ietf.org/doc/draft-pstickler-uri-taxonomy/) oznaczał *Uniform Resource Terms*. Projekt wygasł i nie jest standardem IETF. Nie opisuje adresowania czasu. URT może być nazwą projektu, ale komunikacja nie powinna przypisywać mu pierwszeństwa wynalezienia skrótu.

Anonimowe odczytanie [publicznych repozytoriów organizacji uritime](https://api.github.com/orgs/uritime/repos?per_page=100) zwróciło HTTP 200 i pustą tablicę 18 listopada o 11:48:48 UTC. Odpowiedź zachowano w materiale badawczym. Nie daje to wiedzy o repozytoriach prywatnych, wcześniejszej pracy ani uprawnieniach do publikacji.

[RFC 7595](https://www.rfc-editor.org/rfc/rfc7595.html) opisuje uzasadnianie i rejestrację schematów oraz ograniczanie kolizji nazw prywatnych. Właściwa etykieta brzmi **„eksperymentalny profil URI URT v1”**. `UR*` może oznaczać rodzinę projektów; gwiazdka nie jest dozwolonym znakiem nazwy schematu. `urn:urt:` nie omija rejestracji przestrzeni URN wymaganej przez [RFC 8141](https://www.rfc-editor.org/rfc/rfc8141.html).

## 2. Co przyjmujemy z istniejących specyfikacji

| Źródło | Element przydatny URT | Granica ponownego użycia |
|---|---|---|
| [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html) | Budowa URI, rozdzielenie komponentów i kodowanie | Nie definiuje „wykonaj za pięć minut”. |
| [RFC 3339](https://www.rfc-editor.org/rfc/rfc3339.html) i [RFC 9557](https://www.rfc-editor.org/rfc/rfc9557.html) | Znaczniki czasu, offsety i adnotacje strefy | Nie opisują misfire, ponowień ani uprawnień. |
| [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545.html) | Reguły kalendarzowe i planowane wystąpienia | URT deklaruje ograniczony profil, nie pełne iCalendar. |
| [IANA tzdb](https://www.iana.org/time-zones) | Dane stref i zmian czasu urzędowego | Opublikowana wersja nie dowodzi wersji użytej przez proces. |
| [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html) | JCS: deterministyczne bajty JSON | Nie definiuje równości czasu ani autentyczności. |
| [RFC 4648](https://www.rfc-editor.org/rfc/rfc4648.html) | Alfabet base64url | Brak paddingu musi określać profil. |
| [W3C OWL-Time, Recommendation 2017](https://www.w3.org/TR/2017/REC-owl-time-20171019/) | Punkt, przedział, trwanie i relacje czasowe | Słownik pojęć, nie silnik zadań. |
| [W3C Media Fragments](https://www.w3.org/TR/media-frags/) | Przykład przedziału `[początek, koniec)` | `#t=10,20` wskazuje fragment medium. |
| [EDTF, Library of Congress](https://www.loc.gov/standards/datetime/) | Daty niepewne i przybliżone; końce otwarte lub nieznane | Wartość opisowa wymaga rozstrzygnięcia przed wykonaniem. |

Dla OWL-Time wskazano datowaną Recommendation. Strona bez daty przedstawia również późniejszą Candidate Recommendation Draft; nie należy mieszać ich statusu.

## 3. Przyjęta gramatyka i kanonizacja

Właściciel specyfikacji wybrał poniższe formy. Nawiasy oznaczają metazmienne, nie literalną część adresu:

```text
urt:v1:sha256:<64lowerhex>
urt:v1:instant:2026-11-18T12:00:00Z
urt:v1:interval:2026-11-18T12:00:00Z/2026-11-18T13:00:00Z
urt:v1:json:<unpadded-base64url-of-canonical-document>
```

Ten kształt mieści się w składni URI. Profil powinien odrzucać nieokreślone komponenty: authority, query i fragment. Złożony opis przenosimy w dokumencie; base64url usuwa potrzebę wkładania surowych nawiasów RFC 9557 lub separatorów RRULE do ścieżki. Dekoder powinien egzekwować alfabet, kanoniczny zapis, długość wejścia i rozmiar dokumentu. Base64url nie szyfruje danych.

Kolejność obliczania tożsamości: **walidacja → normalizacja semantyczna URT → JCS → SHA-256**. Ten sam znormalizowany dokument ma dawać ten sam adres niezależnie od formatowania JSON. Zmiana normalizacji wymaga wersjonowania. Adres skrótu identyfikuje zawartość; znalezienie jej wymaga wskazanego rejestru lub dostarczonego dokumentu. Nie oznacza automatycznego pobierania przez sieć.

RFC 8785 jest dokumentem Informational. JCS zachowuje napisy Unicode, sortuje klucze według UTF-16 i odrzuca nieprawidłowe Unicode oraz liczby nieskończone i NaN. Nie wykonuje normalizacji Unicode. Duplikaty kluczy należy wykryć przy parsowaniu, zanim parser utraci je w słowniku. Równoważność offsetów pozostaje zadaniem modelu URT przed JCS.

Przyjęta zależność [`rfc8785==0.1.4`](https://pypi.org/project/rfc8785/0.1.4/) ma publiczną stronę wersji i deklaruje implementację w Pythonie bez zależności, zwracającą bajty UTF-8. To dowód dostępności i deklarowanego interfejsu, nie wykonana w tym badaniu kwalifikacja. Własne `json.dumps(sort_keys=True)` nie powinno zastępować JCS.

## 4. Osobne typy

Projekt powinien rozdzielić sześć pojęć:

- **Instant:** jeden rozstrzygnięty moment, kanonicznie reprezentowany w UTC.
- **Interval:** skończony przedział `[start,end)`, gdzie `start < end`; koniec jest wyłączony.
- **Relative:** niezmienny anchor i jawne przesunięcie, rozstrzygane do czasu absolutnego.
- **Schedule:** wersjonowany przepis wyznaczania wystąpień, zawierający regułę i dane strefy.
- **Occurrence:** planowane wystąpienie, którego tożsamość nie zależy od rzeczywistego wysłania.
- **Task binding:** osobny dokument łączący adres czasu, zadanie i politykę dostarczenia.

To decyzje profilu URT. Nie wszystkie wynikają z jednego standardu. Dla instant strefa wejściowa nie musi zmieniać tożsamości momentu. Dla harmonogramu lokalna godzina i strefa stanowią część znaczenia; przeliczenie startu na UTC nie wystarcza.

„Za dziesięć minut” wymaga zapisanego punktu odniesienia, np. potwierdzonego przyjęcia żądania. Ponowienie nie może odczytywać nowego `now`. Relatywność URI według RFC 3986 dotyczy rozwiązywania referencji względem adresu bazowego; nie definiuje arytmetyki czasu.

Stałe okresy w sekundach należy oddzielić od reguł kalendarzowych. Rdzeń obsługujący czas upływający może odrzucać miesiące i lata w duration. Niepewne daty EDTF i nieznane końce przedziału pozostają opisem, dopóki osobna polityka nie wyznaczy jednoznacznego terminu.

## 5. Strefy, sekundy przestępne i powtarzalność

RFC 3339 dopuszcza sekundę `:60` pod warunkami dotyczącymi sekund przestępnych, a nie dopuszcza godziny 24. Wykonawczy URT może mieć węższy zakres: określoną precyzję i jawne odrzucenie nieobsługiwanej sekundy przestępnej. Nie wolno jej po cichu zaokrąglać. Odrzucanie `-00:00` należy opisać jako ograniczenie profilu, a nie niepoprawność tego zapisu w standardzie.

RFC 9557 rozróżnia informację strefową i adnotacje krytyczne. Nieznana albo sprzeczna adnotacja krytyczna wymaga obsługi błędu. Aktualizacja znaczenia `Z` oznacza, że znany moment UTC nie przesądza lokalnego offsetu; `Z[Europe/Warsaw]` nie jest automatycznie błędem równoważnym sprzecznemu `+00:00[Europe/Warsaw]`.

W iCalendar `COUNT` i `UNTIL` wykluczają się, `UNTIL` jest włączające, a wykluczenia mają pierwszeństwo. Niepoprawne daty i nieistniejące lokalne czasy generowane przez recurrence są pomijane. Samodzielny zoned DATE-TIME ma inne reguły: dla powtórzonej godziny wybiera pierwsze wystąpienie, a dla luki offset sprzed przejścia. `RECURRENCE-ID` zachowuje pierwotny termin również po przeniesieniu wystąpienia.

**Decyzja URT v1:** zamknięty podzbiór DAILY/WEEKLY/MONTHLY, jawne reguły DST i odrzucanie nieobsługiwanych pól. Niepoprawny początkowy DTSTART może być odrzucony jako ograniczenie profilu. Nie wolno obiecywać pełnej zgodności iCalendar na podstawie kilku reguł.

Reguły urzędowe się zmieniają, więc harmonogram powinien wskazywać rzeczywiście użyte dane tzdb, np. wersję i skrót pliku TZif. Aktualizacja stref nie powinna przepisywać historii wykonania. Rozwinięcie reguły wymaga skończonego horyzontu, limitu wyników i limitu pracy; przekroczenie budżetu powinno zwrócić błąd zamiast pozornie kompletnej listy.

## 6. Nowa semantyka: dostarczenie do Autodo

Standardy reprezentacji czasu nie rozstrzygają całego protokołu wykonania. Proponowany kontrakt powinien oddzielać:

| Pojęcie | Znaczenie wymagające jawnej definicji |
|---|---|
| `not_before` | Najwcześniejszy dopuszczalny start. |
| `start_deadline` | Ostatni moment rozpoczęcia. |
| `completion_deadline` | Termin zakończenia, jeśli system potrafi go egzekwować. |
| `runtime_timeout` | Budżet rozpoczętej próby. |
| Misfire | Decyzja po spóźnieniu: pominięcie, scalenie lub ograniczone nadrobienie. |

Adapter może mapować część pojęć na obecny kontrakt Autodo. Nie powinien przypisywać polu `deadline` wszystkich znaczeń jednocześnie. Okno zakończone przed dostarczeniem pozostaje zakończone; przesunięcie go na „teraz” zmieniłoby intencję.

Wystąpienie otrzymuje stały klucz idempotencji, a kolejne próby osobne identyfikatory. Rejestr dostarczenia zachowuje decyzje o pominięciu i scaleniu. Utrata odpowiedzi wymaga sprawdzenia skutku albo ponowienia tego samego żądania przy współpracy odbiorcy. Skrót zawartości i lokalna transakcja nie gwarantują globalnego „dokładnie raz”.

Zgoda na wykonanie, tożsamość wykonawcy i dostęp do connectora pozostają poza adresem czasu. Przyjęcie, wysłanie, zaobserwowanie skutku i weryfikacja są różnymi stanami. Żądanie anulowania nie dowodzi anulowania rozpoczętej operacji.

Do budżetu trwającej próby proponujemy zegar monotoniczny; do trwałej intencji i wznowienia — zapisane terminy UTC z jawną polityką skoków zegara. To wymaganie projektu wykonawczego, nie gwarancja zapewniana przez timestamp.

## 7. Bramka kwalifikacji

Przed deklaracją gotowości potrzebne są testy równoważności adresów, JCS, granic przedziału, trwałego anchora, DST, liczenia wystąpień, wykluczeń, wersji tzdb i budżetów rozwijania. Integracja wymaga prób utraty odpowiedzi, restartu, spóźnienia oraz powtórnej materializacji tego samego horyzontu.

Wyniki należy raportować osobno. Badanie potwierdza podstawy i granice projektu; nie potwierdza wdrożenia, rejestracji IANA, dostępu do prywatnych repozytoriów ani rzeczywistego wykonania zadań.
