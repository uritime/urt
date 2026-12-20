# URT serialization contract

Dokument opisowy dla wersjonowanej serializacji URT v1. Kanonicznym formatem
tekstowym pozostaje JSON z normalizacją [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785.html)
JCS; schematy i wektory testowe są wersjonowane razem z profilem.

## Schematy JSON Schema

| Plik | Wersja | Rola |
| --- | --- | --- |
| `descriptor-v1.schema.json` | `urt`: `"1"` | Zamknięta struktura pięciu rodzajów deskryptorów: `instant`, `interval`, `relative`, `rate`, `schedule`. |
| `temporal-intent-v1.schema.json` | `urt.temporal-intent/v1` | Wejściowa intencja temporalna z AST, kontekstem i provenance. |
| `resolution-v1.schema.json` | `urt.resolution/v1` | Wynik deterministycznego rozwiązania intencji. |
| `temporal-monitor-v1.schema.json` | `urt.temporal-monitor/v1` | Ograniczony kontrakt monitora procesu. |

Walidacja schematu jest warunkiem koniecznym, ale nie wystarczającym:
`normalize()` dodatkowo sprawdza kalendarz, strefy, DST, tzdb, limity
rozmiaru i kanoniczność. Duplikaty kluczy JSON, `NaN`/`Infinity` i
niebezpiecznie duże liczby całkowite są odrzucane przed haszowaniem.

## Kanoniczna tożsamość

1. Deskryptor jest normalizowany do postaci kanonicznej (UTC `Z`, posortowane
   `exdates`, kanoniczne `PT<n>S`, posortowane klucze JSON).
2. `canonical_bytes()` zwraca dokładne bajty JCS; `digest()` to SHA-256 tych
   bajtów.
3. Referencja inline: `urt:v1:instant:<UTC>`, `urt:v1:interval:<start>/<end>`.
4. Referencja rejestrowa: `urt:v1:sha256:<64-hex>`; hash nigdy nie rozwiązuje
   referencji sam z siebie i nie przyznaje uprawnień wykonania.

Golden fixtures sprawdzają dokładne bajty JCS, np. dla
`{"urt":"1","kind":"instant","at":"2026-11-18T12:00:00Z"}` kanoniczne bajty to
`{"at":"2026-11-18T12:00:00Z","kind":"instant","urt":"1"}`.

## Opcjonalny Protobuf (wire mapping)

Opcjonalny, zamknięty kontrakt proto3 używa stabilnych numerów pól; nie jest
wymaganą zależnością runtime i nie zastępuje JCS jako tożsamości
referencyjnej.

| Komunikat | Pole | Numer | Typ |
| --- | --- | --- | --- |
| `Descriptor` | `schema` | 1 | `string` (`"urt.v1"`) |
| `Descriptor` | `instant` / `interval` / `relative` / `rate` / `schedule` | 2 / 3 / 4 / 5 / 6 | `oneof kind` |
| `Instant` | `at` | 1 | `string` |
| `Interval` | `start`, `end` | 1, 2 | `string` |
| `Relative` | `anchor`, `offset_seconds` | 1, 2 | `string`, `sint64` |
| `Rate` | `start`, `every_seconds`, `count`, `until`, `exdates` | 1..5 | `string`, `int64`, `optional int64`, `optional string`, `repeated string` |
| `Schedule` | `dtstart`, `tzid`, `tzdb_iana`, `tzdb_sha256`, `rrule`, `exdates` | 1..6 | `string` / `repeated string` |

Dekoder fail-closed odrzuca nieznane pola, zły wire type, obcięte varinty,
duplikaty pól pojedynczych, wiele rodzajów w `oneof` oraz dane niezgodne z
`normalize()`. Golden fixtures wire są ustalone bajtowo dla `Instant` i
`Interval`.
