# Zmiany

## 0.2.0 — 2026-11-18

- Trwały Materializer i CLI config/init/status/tick/run z kursorem i lease/fence.
- Wznowienie partii po awarii, ograniczenie horyzontu i pracy oraz brak cofania kursora.
- Weryfikacja zamrożonego bindingu i kotwicy także przy odzyskiwaniu kompletnej partii.
- Silna tożsamość Store UUID/generation i jawny upgrade starych pinów po readback.
- Integracja z Autodo0.2 oraz testy CLI, recovery i zmiany tożsamości.
- Format deskryptora URT v1 i jego tożsamości pozostają niezmienione.

## 0.1.0 — 2026-11-18

- Pierwszy niezależny eksperymentalny profil URI URT v1: instant, interval,
  relative, rate i ograniczony schedule.
- Ścisły czytnik JSON, normalizacja czasu, RFC 8785 JCS i content references.
- Resolver z ograniczonym horyzontem, przypiętymi plikami TZif i regułami DST.
- Lokalny rejestr treści i niezmiennych kotwic; trzynaście relacji przedziałów.
- CLI oraz powiązanie dowolnego identyfikatora zasobu z wartością czasową.
- Oddzielny adapter do bieżącego Autodo 0.1.1, planowanie bez SDK, trwały ledger
  schema v2, przypięcie targetu i odtwarzanie utraconych potwierdzeń.
- Paczka źródeł, instalacja offline z gotowych wheels, testy i przewodnik integracji.

Wersja profilu, wersja pakietu i wersja schematu lokalnej bazy są oddzielnymi
numerami. Wydanie nie rejestruje schematu URI. Zmiany rdzenia Autodo0.2.0
są dostarczone w odrębnym projekcie, poza biblioteką URT.
