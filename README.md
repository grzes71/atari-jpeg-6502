# JPEG-6502 → J6P

Stratny kodek obrazu dla Atari 8-bit: kompresor w Pythonie, dekompresor na
MOS 6502 (MADS). Obsługuje tryby ANTIC **D**, **E** (4 kolory, do 160×192;
D ma 96 linii) i **F** (2 kolory, do 320×200).

Format i algorytm opisuje [spec-2.0.0.md](spec-2.0.0.md). W skrócie: każdy
piksel jest przewidywany z sąsiadów (tablica rankingów w pliku), a strumień
bitów zawiera tylko długości serii trafionych przewidywań (kody Eliasa-gamma)
i kolor przy pomyłce. Parametr jakości 1..100 działa tylko w kompresorze:
**1 = bezstratnie**, wyższe wartości pozwalają zmienić więcej pikseli w
zamian za mniejszy plik. Dekoder 6502 jest zawsze ten sam.

## Wyniki na przykładowych obrazach

Rozmiar pliku `.j6p` w bajtach (surowy ekran: 7680 B dla 160×192, 8000 B dla 320×200):

| Obraz | q=1 | q=50 | q=100 |
|-------|----:|-----:|------:|
| title (E) | 1168 | 1041 | 951 |
| funky-bw (F) | 6177 | 5078 | 3165 |
| cover-e (E) | 1383 | 1017 | 711 |
| witcher3-e (E) | 2414 | 1848 | 1377 |

Dekoder 6502: 844 bajty. Czas dekodowania (PAL, ekran wyłączony):
ok. 1,8 s dla 160×192, do 4,7 s dla funky-bw, 5,3 s w najgorszym przypadku
(losowy szum 320×200).

## Instalacja

```bash
python -m pip install -e ".[dev]"
```

Do budowania `.xex` i testów 6502 potrzebny jest
[MADS](https://github.com/tebe6502/Mad-Assembler) — w `PATH` albo wskazany
zmienną `MADS` (np. `set MADS=C:\Apps\Mad-Assembler-2.1.6\bin\windows_x86_64\mads.exe`).

## Użycie

```bash
# 1. Dowolny obraz RGB -> indeksowany PNG dla trybu E (albo --mode D / F)
j6p prepare photo.png picture.png --mode E

# 2. Kompresja z jakością 1..100 (+ podgląd po dekompresji)
j6p encode picture.png picture.j6p -q 50 --preview preview.png

# 3. Przeglądarka dla Atari (wymaga MADS)
j6p xex picture.j6p view.xex

# Inne
j6p decode picture.j6p out.png
j6p info picture.j6p
```

Wejście `encode` to indeksowany PNG: maks. 4 kolory dla D/E, 2 kolory dla F,
szerokość podzielna przez 4 (D/E) lub 8 (F). Kolory Atari są brane z bloku
`atari_colors` zapisanego przez `prepare`, a jeśli go brak — z palety PNG
(najbliższy kolor Atari).

## Dekoder w programie na Atari

```asm
            org $2000
            icl 'j6p_decode.asm'
            ...
            lda #<plik  ; adres pliku .j6p
            sta J6P_HDR
            lda #>plik
            sta J6P_HDR+1
            lda #<ekran ; pamięć ekranu
            sta J6P_DST
            lda #>ekran
            sta J6P_DST+1
            lda #40     ; bajtów na linię ekranu
            sta J6P_STRIDE
            jsr j6p_decode      ; C=0 ok, C=1 to nie jest plik J6P
```

Używana pamięć (do zmiany w equates na początku pliku): strona zerowa
$80-$A3, bufory $3000-$33FF, tablice $3400-$34FF i $3800-$3BFF.
Przykład pełnego programu: [asm/j6p_view.asm](asm/j6p_view.asm).

## Struktura

| Ścieżka | Zawartość |
|---------|-----------|
| `src/j6p.py` | koder, dekoder referencyjny, część stratna |
| `src/j6p_cli.py` | polecenie `j6p` |
| `src/prepare_image.py` | konwersja RGB → indeksowany PNG (paleta Atari) |
| `src/j6p_6502.py` | budowanie przez MADS i uruchamianie w emulatorze py65 |
| `asm/j6p_decode.asm` | dekoder 6502 |
| `asm/j6p_view.asm` | przeglądarka `.xex` |
| `src/experiments/bench_backends.py` | porównanie metod bezstratnych ([wyniki](benchmarks/backends-2026-12-14.txt)) |
| `samples/` | obrazy testowe |

## Testy

```bash
python -m pytest
```

Testy 6502 (`tests/test_j6p_6502.py`) porównują wynik dekodera 6502 bajt po
bajcie z dekoderem w Pythonie i sprawdzają limit 6 s; bez MADS są pomijane.

Wersja 1.x zastępuje wcześniejszy kodek oparty na DCT (format J650), który
został usunięty.
