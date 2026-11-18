# URT 0.2.0 — wynik lokalnej kwalifikacji

**165/165 PASS, 0 SKIP, 0 failures/errors**, 18 listopada 2026,
Python 3.12.14. Pełny [raport JSON](validation.json) zawiera hashe źródeł,
a [log](tests.txt) nazwy wszystkich testów. Rzeczywisty lokalny Store
Autodo 0.2.0 wybrano jawnie przez `--autodo-source`.

Zakres obejmuje rdzeń profilu v1, CLI, reguły DST i recurrence, ledger,
trwałą tożsamość odbiorcy i migrację starego pinu, trwały materializer,
awarie/restarty i współbieżne claimy. Dodatkowe regresje odrzucają zmianę
bindingu lub kotwicy także przy odtwarzaniu kompletnej partii z receiptów.
Materializacja nie wykonuje celu i nie wywołuje modelu.

W odrębnym teście zestawu integracyjnego nowe koła 0.2.0 zainstalowano do
pustego venv bez indeksu sieciowego i importów źródeł. Przykład materializera
utworzył trzy cele; restart nie dodał kolejnych, recovery lokalnego sukcesu
nie uruchomiło modelu ani drugiej akcji, a zmiana generacji Store dała odmowę.
Pełne wyniki są w `VALIDATION.md` i `evidence/offline-install.json` katalogu
głównego zestawu. Samodzielna paczka URT nie zawiera Autodo ani jego zależności.

Powtórzenie z katalogu URT:

```bash
PYTHONDONTWRITEBYTECODE=1 python scripts/verify.py --autodo-source /sciezka/do/autodo
```

Bez jawnie wybranego Autodo część testów integracyjnych jest pomijana, co
raport zapisuje jako SKIP. Historyczny raport 111 testów znajduje się
w `evidence-history/0.1.0/`; nie jest wynikiem bieżącego wydania.

To lokalna kwalifikacja funkcjonalna, nie benchmark długotrwałego obciążenia,
kwalifikacja efektów konektora ani rejestracja publicznego standardu.
