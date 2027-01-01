# URT ecosystem compatibility, migration and rollback guide

Dokument operacyjny dla konsumentów pakietów `uritime-urt`, `uritime-urtlog`
oraz `uribus`. Nie zastępuje [SPEC.md](SPEC.md) ani dokumentacji pakietów.

## Macierz zgodności

| Element | Wersja / wymaganie | Uwagi |
| --- | --- | --- |
| Python | `>=3.11` | Wszystkie trzy pakiety deklarują `requires-python = ">=3.11"`. |
| `uritime-urt` | `0.3.0` (profil URT v1) | `urt:v1` pozostaje niezmieniony; dodatkowe API są addytywne. |
| `uritime-urtlog` | `0.4.3` | Schemat rekordu `uritime.urtlog.record/v2`; `uribus` wymaga `>=0.4.3`. |
| `uribus` | `0.2.0` | Fasada re-eksportuje runtime URTLog; `uribus.__all__` pozostaje zgodne z URTLog. |
| `tzdata` | `2026.6` (pin w URT) | Deskryptor `schedule` zapisuje `iana` i `sha256` użytego TZif. |
| `rfc8785` | `0.1.4` (pin w URT) | Kanoniczny JCS dla tożsamości i digestów. |

## Importy legacy i fasady

- `uritime_urt` — dotychczasowe importy publiczne pozostają ważne; nowe moduły
  (np. clock/intervals, jeśli wdrożone) są addytywne.
- `urtlog` — dotychczasowe importy z `urtlog.__init__`, `urtlog.dsl`,
  `urtlog.store`, `urtlog.uribus` pozostają ważne; eksporty są rozszerzane
  addytywnie. Moduły pomocnicze można importować bezpośrednio
  (`urtlog.projections`, `urtlog.backup`, `urtlog.otel`, ...).
- `uribus` — `uribus.UriBus`, `UrtLogStore`, `UrtEventRecord` i pozostałe nazwy
  z `uribus.__all__` wskazują tę samą implementację co `urtlog`.
- Nie należy zmieniać `uribus.__all__` na nazwy spoza URTLog bez osobnego
  ticketu integracyjnego i testu zgodności.

## Czysta instalacja

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install ./urtlog ./urt
# lub po wydaniu:
python -m pip install "uritime-urtlog>=0.4.3" "uritime-urt==0.3.0" "uribus>=0.2.0"
python -m pytest -q
```

Wersje z tego audytu pozostają w worktree/ticketach; do czasu zatwierdzonego
wydania konsumenci powinni pinować rewizje Git, nie polegać na nieopublikowanych
numerach wersji.

## Migracje

1. **URT v1** — brak migracji gramatyki; zmiany tzdb wymagają jawnego
   `tzdb_migration` (porównanie horyzontu, nowy deskryptor, historia), nigdy
   cichej podmiany.
2. **Registry / materializer state** — wersjonowane schema w `ur/autodo`;
   przed migracją użyć `preflight_urt_stores` i `backup_urt_stores`; nieznana
   wersja jest odrzucana bez zmiany bajtów.
3. **URTLog rekordy** — historyczne rekordy `uritime.urtlog.record/v1` można
   podnieść jawnym łańcuchem upcastów do `v2`; nie nadpisuj historii w miejscu.
4. **URTLog store** — backup/restore z manifestem SHA-256 i weryfikacją
   łańcucha; retencja archiwizuje usuwane zdarzenia przed usunięciem.
5. **URIBus / idempotencja** — klucze idempotencji i uinty planów są trwałe w
   SQLite; migracja bazy wymaga zachowania tabeli `uribus_idempotency` i
   łańcucha zdarzeń.

## Rollback

1. Zatrzymaj writery i odczytaj bieżący SHA/HEAD oraz wersję baz.
2. Dla zmian wyłącznie addytywnych (nowe moduły/eksporty) wystarczy revert
   commita/ticketu; istniejące dane i schematy pozostają nietknięte.
3. Dla migracji stanu przywróć zweryfikowany backup (`restore_store_backup`)
   do pustego katalogu i uruchom weryfikację łańcucha przed ponownym ruchem.
4. Nie usuwaj archiwów retencji ani nie modyfikuj historii zdarzeń ręcznie;
   użyj udokumentowanych narzędzi retencji/recovery.
5. Po rollbacku ponownie uruchom testy pakietu i sprawdź `wellman check`.

## Ryzyka konsumenckie

- Mieszanie wersji `urklog`/`uribus` spoza tego samego wydania może zmienić
  zachowanie idempotencji lub schematu rekordów.
- Zmiana `tzdata` bez migracji deskryptora daje `tzdb_mismatch` (fail-closed).
- Późne zdarzenia wymagają jawnego `recorded_at`/`knowledge_cutoff`; brak
  pola przy aktywnym cutoffie jest odrzucany.
