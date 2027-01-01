# Aktualizacja URT

## Z 0.2.0 do 0.3.0

Zainstaluj nowy wheel; migracja danych nie jest potrzebna. Rejestr, ledger
i stan materializatora zapisane przez 0.2.0 otwierają się w 0.3.0, a referencje
deskryptorów się nie zmieniają. Przed aktualizacją i tak zachowaj kopię baz.

Powrót do 0.2.0 sprawdzono dla danych, które nie używają nowych funkcji. Wersja
0.2.0 nie zna wycofanego materializatora (`retire`) ani pól `plan_handoff`,
`ownership`, `schedule`, `data_binding` i `outputs_expected`. Nie wracaj do niej
po ich użyciu.

Jeżeli instalowano wcześniej ze źródeł oznaczonych 0.2.0, pakiet mógł już mieć
część tych funkcji. Od 0.3.0 wheel i źródła tej samej wersji mają tę samą treść.

# Aktualizacja URT 0.1 / Autodo 0.1.1 do 0.2.0

Aktualizacja kodu i aktualizacja trwałego stanu to oddzielne kroki. Zachowaj
poprzednie pakiety i bazy. Polecenia poniżej uruchamia operator na wybranej
instalacji; tworzenie paczki nie wykonało migracji jego rzeczywistych danych.

## 1. Zatrzymaj procesy korzystające z baz

Zatrzymaj workera Autodo i materializatory. Nie odtwarzaj samodzielnie tylko
jednej z powiązanych baz i nie uruchamiaj dwóch sklonowanych instancji targetu
z identycznym UUID/generacją. UUID identyfikuje linię stanu, a nie fizyczny dysk.

## 2. Zainstaluj nowe pakiety

Dla dołączonej platformy Linux x86_64 / CPython 3.12:

```bash
python -m pip install --no-index --find-links wheelhouse -r requirements-offline.txt
```

## 3. Jawnie zmigruj istniejący Autodo schema1

```bash
autodo --state-dir runtime/autodo store migrate \
  --backup runtime/backups/autonomy-v1.sqlite
```

Migracja rozpoznaje dokładny schemat1, blokuje zapis, wykonuje spójną kopię
SQLite uwzględniającą WAL, dodaje indeksowany deadline oraz UUID/generację i
zatwierdza aktualizację. Zwraca tożsamość i hash kopii. Kopia musi mieć nową
ścieżkę; istniejący plik nie jest nadpisywany. Nieznany schemat i obca baza
powodują odmowę przed DDL. To nie jest uniwersalny naprawiacz uszkodzonych baz.

Jeżeli tworzysz nową instalację, zwykłe `autodo --state-dir runtime/autodo init`
od razu tworzy schema2. Nie uruchamiaj init jako sposobu migracji istniejącej v1.

## 4. Odczytaj tożsamość

```bash
urt autodo identity --autodo-db runtime/autodo/autonomy.db
```

Wynik zawiera `target_id`, identity z `database_uuid` i `generation` oraz
`legacy_path_target_id`. Ten ostatni opisuje oczekiwany stary pin danej ścieżki.
Sam odczyt nie tworzy brakującej bazy.

## 5. Zmień pin istniejącego ledgeru po weryfikacji

Dla każdego używanego binding ID wykonaj upgrade, podając dokładny
`legacy_path_target_id` z poprzedniego kroku:

```bash
urt autodo upgrade-target \
  --autodo-db runtime/autodo/autonomy.db \
  --ledger runtime/deliveries.sqlite \
  --binding-id office-addition-v1 \
  --expected-old-target 'autodo-sqlite-path/v1:file:///pelna/sciezka/runtime/autodo/autonomy.db'
```

W powyższym poleceniu ścieżka jest metazmienną — wstaw rzeczywistą wartość,
a nie ten przykładowy tekst. Baza powinna pozostawać pod dotychczasową ścieżką
na czas przejścia z pinu ścieżki na UUID. Po upgrade jej przeniesienie przy
zachowaniu tożsamości jest możliwe.

Upgrade nie tworzy celu. Każdy wcześniej potwierdzony lub próbowany handoff
musi mieć odpowiadający mu cel i dokładną specyfikację w targetcie. Brak,
niezgodność lub zmiana identity powodują rollback. Pending z attempts=0 i
jawne not_submitted nie wymagają celu w targetcie, bo nie były wysyłane.

Pin, nowe potwierdzenia readback i zapis audytowy zmieniają się atomowo.
Poprzedni target i digest potwierdzenia są zachowane w dowodzie przejścia.
Niepewna dostawa nie staje się ACK tylko przez zmianę pinu — rozstrzyga ją
zwykłe wznowienie handoff. Powtórzenie tego samego upgrade jest idempotentne.

## 6. Zainicjalizuj materializator

Przygotuj konfigurację z nowym target_id i **świadomie wybranym startem**.
Nie wybieraj automatycznie bieżącego czasu, jeśli poprzedni horyzont nie był
rozstrzygnięty. Najpierw wznowienie wcześniejszej partii, potem postęp.
Nakładające się poprawne horyzonty zachowują te same goal ID w ledgerze.

Nowy materializator ma osobny plik kursora. Jego konfiguracja i przypięcie do
ledgeru są niezmienne. Zmiana tych elementów wymaga nowej konfiguracji/state
z jawnym punktem rozpoczęcia; nie przepisuj ręcznie tabel SQLite.

## Odtwarzanie kopii w kolejnych wydaniach

Zgodna kopia bajtowa zachowuje UUID i numer generacji. System nie wykrywa
magicznie, że starsze bajty zastąpiły nowsze. Po kontrolowanym odtworzeniu
operator powinien zwiększyć generację:

```bash
autodo --state-dir runtime/autodo store advance-generation \
  --expected-uuid '<rzeczywisty UUID>' --expected-generation 1
```

Ta operacja wymaga pasującej poprzedniej tożsamości, zapisuje zdarzenie audytowe
oraz unieważnia stare handle i powiązania odbiorcy. Nie kasuje ani nie resetuje
celów, lease, akcji i unknown outcomes. Bieżące wydanie nie wykonuje automatycznej
migracji ledgeru UUID:generacja1 do UUID:generacja2 — potrzebne jest uzgodnienie
stanu i jawne rozpoczęcie właściwej konfiguracji. Komenda upgrade-target dotyczy
konkretnego przejścia legacy-path→UUID, nie dowolnej zmiany odbiorcy.

Pozostaje konieczna walidacja istotnych skutków zewnętrznych i pozostałych
otwartych ticketów. Zamknięcie okna ponownego dispatchu po zapisanym sukcesie
nie rozstrzyga przypadku, w którym efekt wystąpił, ale nie udało się zapisać receipt.
