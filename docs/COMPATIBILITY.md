# Zgodność i zakres URT v1

Ten dokument opisuje **profil wersji 0.1.0**, a nie certyfikat zgodności ani wynik wdrożenia. Podstawy i status źródeł znajdują się w [STANDARDS.md](STANDARDS.md). Reguły struktury określa [descriptor-v1.schema.json](../src/uritime_urt/schemas/descriptor-v1.schema.json); semantykę sprawdzają [model.py](../src/uritime_urt/model.py), [timeutil.py](../src/uritime_urt/timeutil.py) i [recurrence.py](../src/uritime_urt/recurrence.py).

## Macierz zgodności

| Obszar | Obsługiwany zakres | Poza profilem lub jawnie odrzucane |
|---|---|---|
| [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html), URI | Eksperymentalne `urt:v1:`: skrót SHA-256, inline instant/interval, dokument base64url. Generowany schemat jest małymi literami. | Ogólny resolver URL, pobieranie HTTP, authority, query, fragment, percent-encoded warianty URT. Sam odczyt URI nie wykonuje zadania. |
| [RFC 7595](https://www.rfc-editor.org/rfc/rfc7595.html), rejestracja | Projekt i zamknięty profil aplikacyjny. | Nie jest rejestracją IANA ani standardem zatwierdzonym przez IETF/W3C. Brak wpisu `urt` nie dowodzi nowości. Skrót występował wcześniej jako *Uniform Resource Terms*. |
| [RFC 8141](https://www.rfc-editor.org/rfc/rfc8141.html), URN | Istniejący absolutny identyfikator może być nieinterpretowanym kluczem anchora. | Projekt nie rejestruje przestrzeni `urn:urt:`; klucz nie jest uprawnieniem ani zleceniem wykonania. |
| [RFC 3339](https://www.rfc-editor.org/rfc/rfc3339.html), instant | Czterocyfrowy rok, wielkie `T`, sekundy, `Z` lub jawny offset, opcjonalnie 1–6 cyfr ułamka. Wynik kanoniczny w UTC; precyzja **1 µs**. | Sekundy przestępne `:60`, `-00:00`, brak offsetu, godzina 24, ponad sześć cyfr ułamka. To ograniczenia profilu, nie stwierdzenie, że każdy taki zapis jest niepoprawny według RFC. |
| Model czasu | UTC i arytmetyka `datetime` zgodna z typowym modelem POSIX bez reprezentacji sekund przestępnych. Zakres lat 1–9999 po konwersji do UTC. | TAI, tablica sekund przestępnych, gwarancja dokładności zegara fizycznego, automatyczna interpretacja leap smear. |
| [RFC 9557](https://www.rfc-editor.org/rfc/rfc9557.html), adnotacje | Jedna znana strefa IANA `[Zone]` lub `[!Zone]`; kontrola zgodności numerycznego offsetu z rzeczywistą strefą. `Z` nie jest twierdzeniem o lokalnym offsecie. | Inne kalendarze, dowolne adnotacje, nieznane strefy. Surowe nawiasy nie występują w URI inline; opis przechodzi przez JSON i normalizację. |
| [RFC 5545](https://www.rfc-editor.org/rfc/rfc5545.html), kalendarz | Wyłącznie DAILY/WEEKLY/MONTHLY; INTERVAL; COUNT albo UNTIL; nieordinalne BYDAY dla WEEKLY; BYMONTHDAY dla MONTHLY; WKST=MO. EXDATE jako lista rozwiązanych momentów. | Pełne pliki ICS, VEVENT/VTIMEZONE, RDATE, BYSETPOS, BYMONTH, ordinalne BYDAY, inne częstotliwości i nieznane pola. Nieobsługiwane reguły zwracają błąd. |
| DST i zestaw wystąpień | Początkowa luka lokalna odrzucana; generowane luki i nieistniejące daty pomijane; fold wybiera wcześniejszy moment. COUNT liczy przed EXDATE i filtrem zapytania; UNTIL jest włączające i nie może poprzedzać rozstrzygniętego DTSTART. | Przesuwanie luki do przodu, generowanie obu stron fold, ponowne rozpoczynanie COUNT przy każdym zapytaniu. |
| [IANA tzdb](https://www.iana.org/time-zones) | Pliki z przypiętej zależności `tzdata==2026.6`; deskryptor zapisuje rzeczywistą wersję IANA i SHA-256 użytego TZif. Niezgodność jest błędem. | Zależność od zmiennej systemowej bazy stref; cicha migracja deskryptora przy aktualizacji danych. |
| Duration / relative / rate | Całkowite sekundy wyrażone przez PT…H…M…S. Przesunięcie relative może być ujemne; rate musi być dodatnie. Anchor jest dostarczany jawnie. | Kalendarzowe dni, miesiące, lata, ułamkowe duration i ruchome `now`. Aplikacja przekazująca zwykłą mapę anchorów odpowiada za jej niezmienność. |
| [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html), JCS | Rzeczywista zależność `rfc8785==0.1.4`; Unicode i skończone liczby JSON w dozwolonych polach. Normalizacja modelu poprzedza kanonizację. | Własny zamiennik oparty na sortowaniu kluczy; duplikaty JSON, NaN/Infinity, nieprawidłowy Unicode i niebezpiecznie duże całkowite liczby. JCS nie normalizuje Unicode i nie podpisuje danych. |
| [RFC 4648](https://www.rfc-editor.org/rfc/rfc4648.html), base64url | Jawnie nieuzupełniany znakami `=` zapis; kontrola alfabetu oraz kanonicznych bitów końcowych. | Dowolne znaki, padding, niekanoniczne bity, przekroczenie limitu wejścia. Kodowanie nie jest szyfrowaniem. |
| OWL-Time / EDTF / Media Fragments | Pojęcia pomocne przy projektowaniu, opisane w STANDARDS. | Parser RDF/OWL, niepewne daty EDTF i wykonywanie adresów fragmentów multimedialnych. |

## Limity profilu

Deskryptor po JCS ma najwyżej **65 536 bajtów**. Ogólny czytnik JSON ma limit 1 MiB, a parser URI 90 000 znaków ASCII; żaden z tych większych limitów nie znosi limitu deskryptora.

Timestamp ma do 200 znaków; anchor 2048; tzid 255; RRULE 1024. EXDATE zawiera najwyżej 1024 pozycje wejściowe. Duplikaty są dopuszczalne na wejściu i usuwane podczas normalizacji; pusta lista jest pomijana w postaci normalnej.

COUNT wynosi 1–100 000; kalendarzowy INTERVAL 1–10 000. Wartość bezwzględna duration nie przekracza 315 576 000 sekund. Każde rozwinięcie wymaga zakresu `[after,before)`, limitu wyników 1–10 000 i budżetu pracy 1–1 000 000. Przekroczenie budżetu zwraca błąd zamiast częściowego wyniku udającego pełny zestaw.

## Co gwarantuje schemat JSON

Schemat używa [dialektu draft 2020-12](https://json-schema.org/draft/2020-12/json-schema-validation) i pięciu rozłącznych wariantów: instant, interval, relative, rate oraz schedule. Obiekty są zamknięte. Schemat sprawdza wymagane pola, typy, rozmiary list i napisów, zakres count oraz wykluczenie jednoczesnego count/until w rate.

**Akceptacja przez JSON Schema nie oznacza poprawnego czasu ani dopuszczenia zadania do wykonania.** Wzorce dat sprawdzają kształt. Kod weryfikuje realne daty, UTC/DST, tożsamość tzdb, znaczenie RRULE, COUNT/UNTIL wewnątrz reguły, granice przedziału, sumę duration i rozmiar w bajtach. Parser JSON osobno odrzuca duplikaty kluczy. API wymaga rzeczywistej liczby całkowitej tam, gdzie przewiduje count; schemat `integer` sam nie rozróżnia leksykalnego `1` od `1.0`.

Nie ma deklaracji pełnej zgodności RFC 3339/9557/5545, globalnego „dokładnie raz”, publicznej rejestracji URT ani wykonania skutków zewnętrznych przez bibliotekę adresowania.
