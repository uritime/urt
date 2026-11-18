# Kolejne wydania i przygotowanie do standaryzacji

Stan: 18 listopada 2026. Poniższe ID to **propozycje lokalne**, nie utworzone
numery issues ani przydziały Planfile. Wydanie 0.2.0 zachowuje profil temporalny v1 i dodaje trwały materializator
oraz tożsamość targetu. URT-002 i URT-003 są zaimplementowane w lokalnym
zakresie opisanym w MATERIALIZER.md i raporcie walidacji. Pozostałe pozycje
pozostają planem; nie są automatycznie zamkniętymi issues.

| ID | Priorytet | Projekt | Zadanie i kryterium odbioru |
|---|---|---|---|
| URT-001 | P1 | URT | **Zestaw zgodności dla innych języków.** Wyeksportować przypadki normalizacji, JCS, hash, occurrence i błędów; niezależna implementacja w drugim języku musi zwrócić te same bajty i ID dla wszystkich wektorów. Obecne testy i wektory kalendarza są punktem startu. |
| URT-002 | P1 | URT + Autodo | **Trwały materializator horyzontów.** Zapisywać zakres partii przed przekazaniem; po restarcie wznowić nierozstrzygniętą partię, dopiero potem przesuwać kursor. Testy: crash przed i po każdym commit, skok zegara w przód/wstecz, nakładające się ticki, brak utraconych lub ponownie utworzonych celów. Zależność: trwałe ID targetu, naprawy AUTO-001/002 dla skutków. |
| URT-003 | P1 | Autodo + adapter URT | **UUID instancji bazy.** Store wystawia niezmienny UUID i generację odtworzenia; adapter przypina je w ledgerze. Podmiana bazy pod tą samą ścieżką daje odmowę przed przekazaniem. Jawna procedura migracji istniejącego targetu, bez zgadywania. |
| URT-004 | P1 | URT | **Kontrolowane aktualizacje tzdb.** Narzędzie porównuje stare i nowe rozwinięcie na zadanym horyzoncie, pokazuje przesunięcia, zapisuje nowy descriptor i pozostawia historię. Dwie wersje danych mogą współistnieć; zmiana nie przepisuje dawnych occurrence ID. |
| URT-005 | P2 | URT | **Import/eksport ograniczonego ICS.** Jawna macierz obsługi DTSTART, RRULE, EXDATE i przeniesień RECURRENCE-ID; nieobsługiwane konstrukcje dają czytelny błąd. Niezależne wektory porównawcze obejmują DST, COUNT, UNTIL i EXDATE. |
| URT-006 | P2 | URT | **Migracje i odzyskiwanie stanu.** Wersjonowane migracje rejestru/ledgeru z kopią, preflight, sprawdzeniem integralności i odtwarzalnym rollback. Testy nie zmieniają bajtów nieznanej wersji ani obcej bazy. |
| URT-007 | P2 | URT | **Resolver i podpisy jako oddzielna warstwa.** Opcjonalny HTTP content resolver zwraca dokument zweryfikowany digestem, z ograniczeniami rozmiaru i jawnie wskazanym origin. Podpisy potwierdzają wystawcę; sam SHA-256 nadal nie daje autoryzacji wykonania. Brak automatycznego dereference w parserze. |
| URT-008 | P2 | URT | **Anulowanie i zastępowanie bindingów.** Niezmienna historia wersji, podgląd celów do anulowania, potwierdzenie stanu targetu i osobne rozstrzygnięcie już rozpoczętych operacji. Zmiana harmonogramu nie oznacza, że stary cel przestał działać. |
| URT-009 | P2 | URT / standard | **Ocena nazwy i rejestracja.** Sprawdzić kolizje, zebrać interoperacyjne wdrożenia, przygotować template rejestracji URI według RFC 7595 oraz dokument semantyki, normalizacji, bezpieczeństwa i interoperacyjności. Rejestracja provisional nie jest przyjęciem standardu IETF. |

## Zależności po stronie obecnego Autodo

Aktualny stan napraw jest w `autodo/planning/IMPLEMENTATION-STATUS.md` zestawu wydania.
Historyczny plan URT nie zastępuje istniejącego `planning/REPAIR-PLAN.md` w projekcie
Autodo. Zachowuje dotychczasowe identyfikatory AUTO-001, AUTO-002, AUTO-003,
AUTO-004 i AUTO-008. Właściwa kolejność wdrażania to:

1. Zamknąć okno drugiego dispatchu i zagwarantować sprawdzanie deadline.
2. Dodać trwałą tożsamość targetu oraz zweryfikowane odtwarzanie obu baz.
3. Uruchomić materializację ograniczonych horyzontów z trwałym kursorem.
4. Kwalifikować skutki operacji, opóźnienia i zachowanie podczas restartów na
   docelowym środowisku SubLLM/Autodo, niezależnie od testów reprezentacji czasu.
5. Poszerzać formaty i przygotować propozycję publicznego standardu na podstawie
   zgodności co najmniej dwóch implementacji.

## Otwarte decyzje standardu

Profil v1 celowo zamyka zakres zamiast dodawać znaczenia bez wektorów testowych.
Przyszłe decyzje obejmują: stabilność nazwy `urt`, obsługę wielu tzdb, tożsamość
przeniesionego wystąpienia, przedziały otwarte, niepewność czasu i relacje do
zegara monotonicznego. Każda zmiana znaczenia wpływająca na hash wymaga nowej
wersji profilu, a nie cichej poprawki normalizatora v1.
