---
{
  "schema": "wellmanifest.docs/document/v1",
  "id": "integration-kit-qualification-20270101",
  "kind": "analysis",
  "version": 1,
  "title": "Kwalifikacja URT Artifact Graph Integration Kit 0.1.0 (2027-01-01)",
  "status": "proposed",
  "owner": "uritime/urt",
  "scope": "repository",
  "created": "2027-01-01",
  "updated": "2027-01-01",
  "review_after": "2027-04-01",
  "source_revision": "d26b8da47432938031398850cad0b2bc8445de6b",
  "affected_repositories": [
    "uritime/urt",
    "uritime/autodo"
  ],
  "evidence": [
    "repo://docs/VERIFICATION.md",
    "github://uritime/urt/issues/40",
    "github://uritime/urt/pull/51",
    "github://uritime/urt/pull/52",
    "github://uritime/urt/pull/53"
  ]
}
---

# Kwalifikacja URT Artifact Graph Integration Kit 0.1.0 (2027-01-01)

<!-- docs:section question -->
## Question

Które pozycje oznaczone w zestawie jako niewykonane można zamknąć na jednym
hoście deweloperskim, a które nadal wymagają pracy (PLF-44629)?

<!-- docs:section scope -->
## Scope

Zestaw 0.1.0 przypina `uritime/urt` na rewizji
`34db66457d2e4fa8e967329de203bdb435ecc1b4` (PR #51). Późniejsze PR-y #52 i #53
nie są nim objęte. Nic nie zostało zainstalowane ani wdrożone.

<!-- docs:section method -->
## Method

1. Sprawdzenie `SHA256SUMS` zestawu, a potem `tools/run.py docker --prepare`.
2. `check-report`, natywny odczyt dziesięciu recept i utworzenie paczki zwrotnej.
3. Uruchomienie dwóch recept na kopii raportu z celowo zmienioną bramką.
4. Zestaw `core` w tym samym obrazie, z kodem `uritime/autodo` podłączonym tylko
   do odczytu. Kontener nie miał sieci ani uprawnień.
5. Odczyt dziennika przeglądu kolejek działającej usługi Validatora z 4 godzin.

Drugi agent wykonał niezależnie kroki 1 i 2 na tym samym hoście.

<!-- docs:section evidence -->
## Evidence

| Artefakt | SHA-256 |
| --- | --- |
| Archiwum zestawu | `ab8af3fe98e3e762f0720bb6510159b80284822ea097a55d5e4f331643c81cd5` |
| Manifest zestawu | `40fd50f957d9a16b496e7a7cf6675961a70d267be5e59e0883a2e705eddad01e` |
| Paczka zwrotna | `3a78220795091db4e58881a6352eb40bc2ed274f4687e63a51cc88ebc10014ff` |

Paczka zwrotna jest przechowywana lokalnie i nie została opublikowana.
Środowisko: Docker Engine 29.1.3, Compose 2.36.0, CoTutorial 0.14.0.

<!-- docs:section facts -->
## Facts

| Sprawdzenie | Wynik |
| --- | --- |
| Pliki zestawu względem manifestu | 1958 zgodnych, 0 różnic |
| Kwalifikacja w kontenerze | 422 testy zaliczone, 31 pominiętych, 0 błędów |
| Drugi, niezależny przebieg | te same liczby i te same obrazy bazowe |
| Izolacja kontenera | zgodna z profilem |
| Dziesięć recept w natywnym CoTutorial | zaliczone |
| Dwie recepty na zmienionym raporcie | odrzucone, zgodnie z oczekiwaniem |
| 30 testów wymagających Autodo | zaliczone na `uritime/autodo@74f25e9bcc063c5cf5530c9203b76e53fc6b560e` |

Przegląd kolejek Validatora objął 527 repozytoriów w 44 przebiegach. 526 z nich
było sprawdzonych w każdym przebiegu, a jedno w 15. Najdłuższa przerwa między
zakończeniami przebiegów wyniosła 10,6 minuty. Ostatni przebieg nie wyczerpał
budżetu czasu. 32 przebiegi miały status `degraded`.

W kroku 4 jeden test, `test_cli_registration_subcommands_smoke`, nie przeszedł
przy użyciu zainstalowanego pakietu, bo wheel nie zawiera pliku
`conformance-v1.json`. Przechodzi ze ścieżką `src`, której używa zestaw.

<!-- docs:section hypotheses -->
## Hypotheses

Repozytorium sprawdzone tylko 15 razy mogło zostać dodane w trakcie pomiaru.
Tego nie sprawdzono, podobnie jak przyczyn statusu `degraded`.

<!-- docs:section limitations -->
## Limitations

- Testy Autodo i pomiar Validatora wykonano poza paczką zwrotną, dlatego jej
  raport nadal podaje te zakresy jako niewykonane.
- Pomiar z 4 godzin nie obejmuje restartu usługi ani gwarancji dla pojedynczego
  zadania, których wymaga TDL-01.
- Nie sprawdzono federacji Registry, poświadczeń OneDev, wymiany artefaktów ani
  rzeczywistej inferencji modelu.
- `production_gate` pozostaje `HOLD`, a zgodność z Wellmanifest `INCOMPLETE`.

<!-- docs:section recommendations -->
## Recommendations

1. Uznać przebieg w Dockerze, natywny odczyt recept i testy Autodo za wykonane
   dla przypiętej rewizji.
2. Dla AG-GAP-14 wykonać próbę z restartem i stałym napływem zadań, zamiast
   pisać scheduler od nowa.
3. Następny zestaw przypiąć do rewizji zawierającej PR-y #52 i #53 i dodać do
   niego opcjonalny profil z kodem Autodo.
