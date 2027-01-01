# 10-temporal-loop — Granice Temporal Decision Loop

**Czytnik zapisanego raportu; bez nadawania gotowości.** Odczyt kwalifikacji lokalnych granic TDL; prywatny Validator i wdrożenie wymagają osobnych dowodów.

Właściwy katalog roboczy to katalog wyników runnera, zawierający checks/10-temporal-loop.json.
Sondy tylko odczytują ten plik przez file_contains. Nie uruchamiają obliczeń,
powłoki, usług ani operacji. Pozytywny wynik sond oznacza wyłącznie obecność
wymaganych zapisów. FAIL, NOT_RUN i PARTIAL pozostają tymi klasyfikacjami;
również lokalny PASS nie zmienia production_gate=HOLD, execution_allowed=false
ani acceptance_granted=false.

Sonda SHA sprawdza format pola qualification_sha256, a nie poprawność skrótu
lub ważność dowodu. Semantykę JSON, powiązanie ze źródłowym raportem i jego
skrót sprawdza niezależnie runner. Odczyt tekstowy nie zastępuje tej kontroli.

Plan ma schemat cotutorial.tutorial/v1 i wyłącznie kroki kind=read.
Przeznaczenie: kontrolowane cotutorial verify po kwalifikacji lokalnego CLI.
W tej paczce sprawdzono parser i deklaracje; native CLI/Rust oraz wykonanie
tych sond przez verify pozostają NOT_RUN. Szczegóły: docs/TUTORIALS.md.

```json
{
  "schema": "cotutorial.tutorial/v1",
  "id": "urt-integration-kit-10-temporal-loop",
  "title": "10-temporal-loop: Granice Temporal Decision Loop",
  "summary": "Odczyt kwalifikacji lokalnych granic TDL; prywatny Validator i wdrożenie wymagają osobnych dowodów. Sondy potwierdzają obecność zapisu, nie gotowość ani odbiór zadania.",
  "generator": "integration-kit-read-only-recipes/0.1.0",
  "tags": [
    "urt-integration-kit",
    "read-only",
    "inspection-only",
    "production-hold"
  ],
  "steps": [
    {
      "id": "report-schema",
      "title": "Odczytaj nazwę schematu raportu",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"schema\"\\s*:\\s*\"urt-integration-kit\\.check/v1\"",
        "regex": true
      }
    },
    {
      "id": "report-identity",
      "title": "Odczytaj identyfikator tej kontroli",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"check_id\"\\s*:\\s*\"10\\-temporal\\-loop\"",
        "regex": true
      }
    },
    {
      "id": "inspection-recorded",
      "title": "Potwierdź zapis obserwacji RECORDED",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"inspection_status\"\\s*:\\s*\"RECORDED\"",
        "regex": true
      }
    },
    {
      "id": "classification-present",
      "title": "Odczytaj klasyfikację bez nadawania gotowości",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"result\"\\s*:\\s*\"(PASS|FAIL|NOT_RUN|PARTIAL)\"",
        "regex": true
      }
    },
    {
      "id": "qualification-reference",
      "title": "Odczytaj SHA-256 wskazanego raportu kwalifikacji",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"qualification_sha256\"\\s*:\\s*\"[0-9a-f]{64}\"",
        "regex": true
      }
    },
    {
      "id": "production-hold",
      "title": "Potwierdź zachowaną bramkę produkcyjną HOLD",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"production_gate\"\\s*:\\s*\"HOLD\"",
        "regex": true
      }
    },
    {
      "id": "execution-disabled",
      "title": "Potwierdź brak uprawnienia wykonawczego",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"execution_allowed\"\\s*:\\s*false\\b",
        "regex": true
      }
    },
    {
      "id": "acceptance-not-granted",
      "title": "Potwierdź brak nadanej akceptacji",
      "actor": "machine",
      "kind": "read",
      "description": "Odczyt tekstu z istniejącego raportu. Wynik sondy nie zmienia jego klasyfikacji ani bramek.",
      "depends_on": [],
      "requires_grant": false,
      "probe": {
        "type": "file_contains",
        "path": "checks/10-temporal-loop.json",
        "text": "\"acceptance_granted\"\\s*:\\s*false\\b",
        "regex": true
      }
    }
  ]
}
```
