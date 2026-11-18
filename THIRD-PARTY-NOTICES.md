# Zależności dołączone do wydania

Paczka źródeł zawiera niezmienione koła runtime pobrane z PyPI. Ich pliki
licencyjne znajdują się wewnątrz katalogów `.dist-info` w odpowiednich wheels.
Manifest wydania podaje SHA-256 całych plików. Koło `uritime_urt` zawiera kod
tego projektu na Apache-2.0, z tekstem licencji dołączonym do dystrybucji.

| Zależność | Wersja | Rola | Licencja pakietu | Źródło |
|---|---|---|---|---|
| tzdata | 2026.6 | Pliki TZif IANA 2026f, ładowane bezpośrednio z pakietu | Apache-2.0; szczegóły danych i autorstwa w pakiecie upstream | <https://pypi.org/project/tzdata/2026.6/>; <https://github.com/python/tzdata> |
| rfc8785 | 0.1.4 | Implementacja RFC 8785 JSON Canonicalization Scheme | Apache-2.0 | <https://pypi.org/project/rfc8785/0.1.4/>; <https://github.com/trailofbits/rfc8785.py> |

Python, jego standardowa biblioteka i SQLite są dostarczane przez środowisko
użytkownika. Setuptools i wheel służyły do zbudowania własnego koła; nie są
wymagane do jego instalacji z gotowego `wheelhouse` przy użyciu pip.

Autodo, SubLLM, modele oraz ich zależności nie są dołączone do paczki URT.
Ich instalacja, licencje i kwalifikacja pozostają częścią odrębnych projektów.
