# Kampania URT / Autodo 0.2

Stan: **18 listopada 2026**. Kampania `urt-autodo-020-20261118` zawiera
dziewięć lokalnych propozycji z `urt/docs/ROADMAP.md`: 58 kryteriów odbioru
i 9 zależności między propozycjami. Nie utworzono ticketów ani issues.

## Zawartość i kontrakt

- `urt-proposals.json` — kompletny plan w formacie `autodo.planfile-import/v1`.
- `import-plan.schema.json` — niezmieniona kopia kontraktu istniejącego importera Autodo.
- `issues/URT-001.md` … `issues/URT-009.md` — treści identyczne z polami
  `description` w planie, z zakresem, kryteriami odbioru, dowodami i rollback.
- `evidence/import-preview.json` — rzeczywisty wynik domyślnego podglądu importu.

`URT-001` … `URT-009` są trwałymi identyfikatorami **propozycji**. Nie zastępują
ID przydzielanych przez Planfile ani numerów GitHub. Plan nie ma pola `status`.
Nie przypisano `source_revision`: do tej kampanii nie potwierdzono źródłowego
commit SHA. `external_refs` pozostają puste, ponieważ podczas przygotowania
nie odczytywano sieci i nie weryfikowano zewnętrznych zgłoszeń.

Pole `repository` wskazuje proponowany routing. Adresy `uritime/urt` oraz
`uritime/autodo` nie dowodzą istnienia lub zawartości repozytoriów GitHub.
Ścieżki `files` są względne wobec wskazanego projektu i stanowią wskazówki
zakresu, nie uprawnienia do modyfikacji. Powiązania między projektami opisano
osobno w treści. Każda propozycja zachowuje etykietę `autonomy-frontier`.

## Zakres propozycji

| ID | Priorytet | Routing | Zależności | Zakres |
|---|---|---|---|---|
| URT-001 | P1 / `high` | `uritime/urt` | — | Wektory zgodności i niezależny runner w drugim języku |
| URT-002 | P1 / `high` | `uritime/urt` | URT-003 | Kwalifikacja trwałego materializatora po lokalnym wdrożeniu 0.2 |
| URT-003 | P1 / `high` | `uritime/autodo` | — | Kwalifikacja UUID/generation Store, migracji i powiązania z adapterem |
| URT-004 | P1 / `high` | `uritime/urt` | URT-001 | Porównanie przypiętych wersji tzdb i kontrolowane przejście |
| URT-005 | P2 / `normal` | `uritime/urt` | URT-001 | Ograniczony import i eksport ICS |
| URT-006 | P2 / `normal` | `uritime/urt` | URT-003 | Migracje i odtwarzanie rejestru, ledgera oraz stanu materializatora |
| URT-007 | P2 / `normal` | `uritime/urt` | URT-001 | Oddzielny resolver treści i warstwa podpisów |
| URT-008 | P2 / `normal` | `uritime/urt` | URT-002, URT-003, URT-006 | Jawne zastępowanie i anulowanie bindingów |
| URT-009 | P2 / `normal` | `uritime/urt` | URT-001 | Ocena nazwy i przygotowanie materiału rejestracyjnego URI |

URT-002 i URT-003 opisują istniejącą lokalną implementację 0.2 oraz dalszą
kwalifikację: restart odrębnych procesów, odtwarzanie kopii, konfigurację
docelowego środowiska i weryfikację rzeczywistych skutków. Lokalny wynik
testów jest dowodem dla wykonanych przypadków; nie zamyka automatycznie
całej propozycji. Pozostałe siedem pozycji jest planem dalszych prac.

Historyczne AUTO-001, AUTO-002 i AUTO-008 są odniesieniami w opisach, a nie
nowymi ticketami ani zależnościami spoza bieżącego katalogu. Ich stan należy
czytać w `autodo/planning/IMPLEMENTATION-STATUS.md`. Dotychczasowy plan
`autodo/planning/proposals.json` i historyczne treści issues pozostają odrębne.

## Wykonana weryfikacja

Plan przeszedł walidację dokładnym JSON Schema przy użyciu samodzielnego
`jsonschema`, bez importowania Planfile. Sprawdzono dziewięć unikalnych ID,
zgodność opisów z plikami Markdown, zamknięty zbiór zależności i brak pól
`status`/`source_revision`. Importer następnie zweryfikował DAG i target preflight.

Wywołano istniejący `autodo/tools/planfile_import.py` **bez `--apply`** i bez
`--planfile-source`, z osobnym, nieistniejącym targetem w katalogu tymczasowym
poza paczką. Target nie powstał, a kontener tymczasowy został usunięty po
sprawdzeniu. Zapisany stdout raportuje `sdk_imported: false`,
`target_mutated: false`, pusty `known_bindings` i pusty `external_effects`.
Nie uruchamiano modeli, workerów, Planfile SDK ani integracji sieciowych.

Raport podaje wymagany przez importer pin SDK; nie jest to potwierdzenie
wykonania SDK ani SHA tej paczki. Podgląd nie przydziela rzeczywistych ID.

- SHA-256 bajtów `urt-proposals.json`: `ab00dd874c6e4a52433dd2003d0eabcdc8ff675f7be5b427e71c1f0792bcd9fa`.
- Digest kampanii wyliczony przez importer: `sha256:6ccc0ed7ea2e5f114b41fc8a9a6c7aa716e3709bb2d3420dfe67c4ca8469ee9a`.

## Powtórzenie podglądu

Z katalogu głównego rozpakowanego zestawu, używając nowego dedykowanego
targetu poza checkoutem Git i istniejącym magazynem Planfile:

```sh
python autodo/tools/planfile_import.py planning/urt-proposals.json \
  --root /tmp/urt-planfile-preview-store
```

Domyślny tryb sprawdza dane i wypisuje plan. Ewentualny przyszły import
lokalny i osobna publikacja wymagają własnego przeglądu targetu oraz
aktualnych zgłoszeń pod kątem duplikatów. Przy powtórzeniu tej samej kampanii
należy zachować proposal IDs, treść planu i receipt/manifest importera.
Zmiana planu zmienia digest; nie należy usuwać manifestu ani wymuszać
ponownej alokacji, aby ominąć wykryty konflikt kampanii. Import wielu
ticketów nie stanowi jednej globalnej transakcji z GitHub ani runtime Autodo.
