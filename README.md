# URT 0.3.0 — wheel zgodny ze źródłami i nowe moduły czasu

Niezależny projekt dla `uritime/urt`: moduł `uritime_urt`, polecenie `urt`,
dystrybucja `uritime-urt`. Profil adresowania czasu nadal ma wersję **URT v1**.
Wydanie pakietu 0.3.0 nie zmienia normalizacji ani tożsamości jego deskryptorów.
Repozytorium jest publiczne. Pakiet nie jest opublikowany w PyPI, a schemat nie
jest zarejestrowany w IANA.

## Nowości 0.3.0

Wheel w `wheelhouse/` ma dokładnie tę samą treść co `src/uritime_urt`. Wheel 0.2.0
powstał przed dodaniem tych modułów, choć źródła miały ten sam numer:

- **Czas:** `Clock`, przedziały i ich sumy, selektory zdarzeń, `TemporalIntent`
  i jego rozwiązywanie.
- **Kalendarz:** import i eksport ograniczonego ICS, porównanie wersji tzdb.
- **Stan:** kopie, migracje i odtwarzanie baz, wycofanie materializatora oraz
  zastępowanie bindingów.
- **Zgodność:** resolver treści z podpisami i zestaw zgodności Python/Node.

`urt registration interoperability` działa tylko w kopii repozytorium, bo korzysta
z plików w `tests/vectors` i `tools`, których wheel nie zawiera.

## Nowości 0.2.0

- **Trwały materializator:** zapis partii przed handoff, jawny kursor, wznowienie
  dokładnego zakresu po restarcie, ograniczona liczba partii na tick.
- **Konkurencja:** lease i rosnący fence chronią kursor; stare wykonanie nie może
  zatwierdzić przejętej partii. Nie trzymamy blokady bazy kursora podczas sink call.
- **Tożsamość targetu:** UUID i generacja Autodo Store zastępują zależność od
  ścieżki. Podmiana bazy lub zmiana generacji jest odrzucana.
- **Jawny upgrade:** migracja pinu starego ledgeru wymaga readback wcześniej
  przekazanych celów i porównania ich dokładnych specyfikacji.
- **CLI:** `materializer config|init|status|tick|run`, `autodo identity` oraz
  `autodo upgrade-target`.

## Dokumentacja

Pełny indeks dokumentacji: [docs/README.md](docs/README.md).

- [SPEC](docs/SPEC.md) — specyfikacja profilu URT v1,
- [COMPATIBILITY](docs/COMPATIBILITY.md) — zakres i granice zgodności,
- [STANDARDS](docs/STANDARDS.md) — standardy i granice profilu,
- [MATERIALIZER](docs/MATERIALIZER.md) — trwały materializator horyzontów,
- [AUTODO-INTEGRATION](docs/AUTODO-INTEGRATION.md) — integracja z Autodo,
- [ROADMAP](docs/ROADMAP.md) — kolejne wydania i standaryzacja,
- [VALIDATION](evidence/VALIDATION.md) — raport walidacji.

## Instalacja

Sam URT wymaga Python 3.11+, `tzdata==2026.6` i `rfc8785==0.1.4`. Nie wymaga GPU,
modelu ani Autodo do walidowania i rozwijania czasu. W katalogu projektu:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --no-index --find-links wheelhouse uritime-urt==0.3.0
urt --version
python examples/temporal_demo.py
```

Główny zestaw wydania zawiera także osobny Autodo0.2 i pełny wheelhouse integracji
kwalifikowany na Linux x86_64 / CPython3.12. Z jego katalogu głównego:

```bash
python -m pip install --no-index --find-links wheelhouse -r requirements-offline.txt
python urt/examples/materializer_demo.py
```

Przykład używa tymczasowych baz, prawdziwego Store i jednej lokalnej operacji
`math.add`. Model jest kontrolowaną fiksturą odrzucającą każde wywołanie;
przykład nie uruchamia SubLLM ani zewnętrznego efektu.

## Profil czasu v1

Obsługiwane rodzaje: `instant`, `interval`, `relative`, `rate`, `schedule`.
Czytelne URI inline i referencja zawartości:

```text
urt:v1:instant:2026-11-18T14:00:00Z
urt:v1:interval:2026-11-18T14:00:00Z/2026-11-18T15:00:00Z
urt:v1:sha256:<64lowerhex>
```

Referencja wynika z walidacji, normalizacji czasu, RFC8785 JCS i SHA-256.
Harmonogramy korzystają z ograniczonego RRULE oraz rzeczywistego TZif z
przypiętego pakietu tzdata (IANA2026f). Obsługiwany zakres i granice zgodności
są w [COMPATIBILITY](docs/COMPATIBILITY.md) i [STANDARDS](docs/STANDARDS.md).

## Przetwarzanie w czasie

`Materializer` korzysta z trzech oddzielnych plików: stanu kursora, ledgeru
przekazań i bazy Autodo. Konfiguracja jest niezmienna, a jej hash identyfikuje
plan. `tick(now=...)` ma jawny czas i budżet; `run` wywołuje tick z zegarem UTC,
a oczekiwanie lokalne i kontrola upływu lease korzystają z zegara monotonicznego.

Kursor potwierdza materializację albo jawną decyzję `not_submitted`. Nie
potwierdza wykonania operacji. Nierozstrzygnięte przekazanie zatrzymuje kursor.
Każde wystąpienie ma jeden stały goal ID, `not_before`, `deadline`, `max_runs=1`.
Adapter nie emituje `repeat_seconds`.

Domyślnie StoreSink wymaga trwałej tożsamości Autodo0.2. Użycie starego SDK jest
możliwe wyłącznie przez jawny `legacy_path_identity=True` / CLI
`--legacy-path-identity`; ten tryb nie daje ochrony UUID i nie jest podstawą
nowej instrukcji materializatora.

## Testy i rozwój

```bash
PYTHONPATH=src AUTODO_SOURCE=../autodo python -m unittest discover -s tests -v
```

Bez `AUTODO_SOURCE` testy rzeczywistego Store są jawnie pomijane. Aktualne
liczby i zakres wykonania są w raporcie walidacji; historyczne wyniki 0.1.0
pozostają w `evidence-history/0.1.0`.

Pozostają ograniczenia opisane w dokumentacji: brak globalnego exactly-once,
pełnego ICS, migracji dowolnych uszkodzonych baz i automatycznej naprawy
rozbieżnych kopii zapasowych. Bity skopiowanej bazy z tym samym UUID i generacją
nie są samodzielnie rozpoznawane jako nowa instancja — procedura odtworzenia
musi jawnie zmienić generację. Zmiana generacji wymaga ponownego uzgodnienia
powiązań, a nie automatycznego zaakceptowania nowego odbiorcy.

Licencja Apache-2.0; [THIRD-PARTY-NOTICES](THIRD-PARTY-NOTICES.md).
