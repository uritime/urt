# URITime ecosystem verification summary

Stan: audyt z 2026-12-19/20. Wszystkie zmiany pozostają w ticketach/worktree;
nie wykonano commitów, push ani publikacji pakietów.

## Baseline

| Repo | Base SHA |
| --- | --- |
| `urt` | `a14fc49f207c322142a186dcb7b93e0c46e2e54c` |
| `urtlog` | `78cdc0f539247518099b378fa3b28cf1fc11c328` |
| `uribus` | `7bec8f9c6c22ad8ca1677dd9b23aa7d4943b451b` |

## Testy wyjściowe i po zmianach

| Repo | Baseline | Po zmianach (worktrees) |
| --- | --- | --- |
| `urt` | 195 passed, 30 skipped, 161 subtests | do 200 passed, 30 skipped, 161 subtests (zależnie od worktree) |
| `urtlog` | 781 passed, 1 skipped | do 789 passed, 1 skipped (zależnie od worktree) |
| `uribus` | 65 passed, 8 skipped, 23 subtests | do 71 passed, 8 skipped, 23 subtests (zależnie od worktree) |

Każdy ticket ma własny targeted test (lub contract/golden/property test)
oraz pełny suite; wszystkie zgłosiły `GOV-PASS` przez
`./project/governance-check.sh --base main`.

## Benchmarki (mediana z 3 przebiegów, o ile wskazano)

| Repo / operacja | Baseline | Po / pomiar |
| --- | ---: | ---: |
| urt normalize p50 | 0.0307 ms | 0.0277 ms |
| urt resolve p50 | 0.1295 ms | 0.1500 ms |
| urt expand p50 | 2.1949 ms | 2.3400 ms |
| urt maxrss | 29844 KiB | 29808 KiB |
| urtlog append avg | 1.4068 ms | 1.2337 ms |
| urtlog query p50 | 2.9652 ms | 2.3167 ms |
| urtlog maxrss | 34572 KiB | 34768 KiB |
| uribus call p50 | 3.0688 ms | 2.8889 ms |
| uribus call p95 | 3.7692 ms | 3.4868 ms |
| uribus maxrss | 31984 KiB | 32176 KiB |

Dodatkowe pomiary nowych modułów (jednorazowe, bez baseline):

- 500-event projection rebuild: 1.220 ms; 500-record agent context: 7.638 ms.
- Queue 1000 puts: 1.561 ms (900 drop-oldest, 100 drained); cursor fetch+ack 1000: 13.738 ms.
- 500 span mappings: 5.613 ms; JSONL export/import 500: 3.413 / 2.648 ms.
- 500 historical v1→v2 upcasts: 18.368 ms.
- 10k storage run: append p95 1.916 ms, query p95 84.81 ms, replay p95 793.34 ms,
  cold start 6.093 ms, reopen 1.287 ms, maxrss 56236 KiB, disk 33,089,932 B.
- 100k storage run: append p95 1.800 ms, query p95 528.17 ms, replay p95 9129.29 ms,
  cold start 3.940 ms, reopen 1.079 ms, maxrss 60664 KiB, disk 331,228,063 B, total 154.75 s.
- 100 bus calls: p50/p95/p99 3.489/4.699/6.161 ms, throughput 281.43 calls/s,
  restart replay 0.762 ms, maxrss 32136 KiB, disk 1,822,846 B.

## Cross-repo E2E smoke (worktree sources)

Scenariusz wykonany na źródłach worktree (URT ticket-022 clock/interval,
URTLog ticket-269 causality/bitemporal/corrections, URIBus ticket-020 async
bridge):

- deterministyczne rozwiązanie intencji URT (`resolved`, `2026-01-01T09:10:00Z`),
- `FakeClock.advance(600)` bez `sleep`,
- zapis PLAN/LOG, audyt causality bez osieroconych rekordów,
- korekta append-only i deterministyczne rozwiązanie widoku,
- bitemporal replay z późnym zdarzeniem ukrytym przed knowledge cutoff,
- asynchroniczne wywołanie UriBus przez `AsyncUriBusBridge` + shutdown.

Wynik: `{"urt_resolution":"resolved","clock":"ok","causality":"ok","correction":"ok","bitemporal":"ok","async_bus":"succeeded"}`.

## Cross-repo failure smoke (worktree sources)

- `urtlog` JSONL stream (ticket-271): uszkodzona linia trafiła do kwarantanny
  (`imported=2`, `quarantined=1`, checkpoint zapisany).
- `urtlog` backup/restore (ticket-275): restore z weryfikacją łańcucha
  (`chain_verified=true`), tamper odrzucony (`tampered_rejected=true`).
- `uribus` delivery (ticket-018): DLQ po dwóch nieudanych redrive jest
  `exhausted`; budżet retry blokuje kolejną próbę (`retry_budget`).
- URT ticket-023 property/fuzz: losowe niepoprawne wejścia i limity rozmiaru
  kończą się `URTError` bez nieoczekiwanych wyjątków.

Wynik: `{"jsonl_quarantine":2,"quarantined":1,"checkpoint":true}`,
`{"backup_restore_chain":true,"tampered_rejected":true}`,
`{"dlq_redrive_exhausted":true,"retry_budget_enforced":true}`.

## Shared golden contract (ticket-038)

`models/golden-contract-v1.json` (`uritime.golden-contract/v1`,
`schema_version=1`) definiuje wspólne identyfikatory `URL`/`URI`/`URN`/`URT`,
deskryptor URT, rekordy DSL `LOG`/`PLAN`, statusy per rodzaj i typowane błędy.

- `models/test_golden_contract.py` waliduje schemat `descriptor-v1`, roundtrip
  `normalize`/`parse_uri`/`to_uri`, kanoniczne bajty, prefiksy/statusy DSL oraz
  unikalność kodów błędów (2 testy bazowe).
- Trzeci test waliduje fixture cross-repo: `urtlog.dsl.parse_dsl_line` parsuje
  rekordy, a `uribus.record_builder.build_record` odbudowuje identyczny DSL
  (automatyczny skip, gdy sibling checkouty nie są dostępne).
- Wynik: 3 passed; pełny suite URT: 198 passed, 30 skipped, 161 subtests.
- `urtlog` `ticket-279`: `models/test_shared_golden_contract.py` waliduje fixture
  przez `DSL_KIND_PREFIXES`, `VALID_STATUSES`, kody błędów i roundtrip
  `parse_dsl_line`/`to_dsl`; 2 passed, pełny suite 781 passed, 1 skipped.

## Mapa ticketów (worktrees)

- `urt`: 022 clock/interval algebra; 023 property tests; 024 NL→URT benchmark;
  025 governance POA/errors; 026 docs index; 027 sport E2E; 028 time semantics;
  029 golden serialization; 030 optional Protobuf; 031 temporal relations;
  032 time/serialization docs; 033 architecture ADR; 034 migration guide;
  035 CI compatibility matrix; 036 verification summary; 037 README navigation;
  038 shared golden contract fixtures + cross-repo validation.
- `urtlog`: 269 causality/bitemporal/corrections; 270 projections/agent context;
  271 OTel/JSONL stream; 272 schema upcast; 273 storage benchmark;
  274 sink contracts; 275 backup/restore; 276 CI matrix; 277 architecture;
  278 verification summary.
- `uribus`: 018 protocols/delivery; 019 subscriptions/backpressure; 020 async
  bridge; 021 bus benchmark; 022 transport contract; 023 query parity;
  024 CQRS contract; 025 registry contract; 026 CI matrix; 027 README navigation.

## Znane pozostałości

- `wellman check` w `urt` nadal zgłasza 3 wcześniejsze błędy inwentarza:
  `GOV-DOCS-INDEX-MISSING`, `GOV-LOGS-MISSING`, `GOV-POA-MISSING` — są one
  rozwiązane w osobnych ticketach 025/026, ale w pojedynczym worktree mogą
  jeszcze występować; dopiero po integracji wszystkich ticketów znikną.
- Ostrzeżenia `GOV-SECRET-PATTERN-003`, `GOV-RUNTIME-DRIFT-003`,
  `GOV-REQUIREMENT-UNVERIFIED` są środowiskowe/wcześniejsze.
- Brak automatycznego push/merge/publikacji; wymagane niezależne zatwierdzenie
  i integracja ticketów.
