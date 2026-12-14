# J6P — lossy picture codec for 6502 (spec 2.0.0)

It replaces the DCT-based J650 format. The back end (context prediction +
gamma runs) was chosen from the benchmark in
`benchmarks/backends-2026-12-14.txt`. Reference implementation:
`src/j6p.py` (encoder and a decoder that mirrors the 6502 one), CLI
`j6p` (`src/j6p_cli.py`).

## 1. Goals and limits

- Compressor: Python only. Decompressor: 6502 (Atari 8-bit, MADS).
- Screen modes: ANTIC **D** and **E** (4 colors, 2 bits per pixel, up to 160
  pixels wide) and ANTIC **F** (2 colors, 1 bit per pixel, up to 320 wide).
  Maximum height: E 192 lines, F 200 lines, D 96 lines (one ANTIC D line is
  two scan lines tall, so 96 lines fill the screen).
- Input: indexed PNG. `src/prepare_image.py` turns any RGB picture into one.
- Quality knob `q` = 1..100. `q = 1` is lossless (bit-exact). Higher values
  allow the encoder to change more pixels in exchange for fewer bits.
- The 6502 decoder never sees `q`; every file decodes with the same code.
- Decode time must stay under 6 seconds on a PAL Atari.

## 2. How it works

The decoder walks the picture in row order, pixel by pixel. For each pixel
it builds a *context* from already decoded neighbours and looks up a
*ranking* of the colors for that context in a table stored in the file.
Most of the time the pixel equals the rank-0 color (a "hit"). The
bitstream only stores how many hits come in a row, and for each miss which
of the other colors it is.

Lossy coding happens only in the Python encoder: before writing the
bitstream it may replace a pixel with its predicted color when that saves
bits. Every flip removes a miss and joins two runs, so the encoder can
compute the exact saving and weigh it against the visual cost. `q` sets
that trade-off (see section 5).

## 3. File layout

All multi-byte numbers are little-endian.

| Offset | Size | Field |
|-------:|-----:|-------|
| 0 | 4 | Magic `J6P1` |
| 4 | 1 | ANTIC mode: `0x0D`, `0x0E` or `0x0F` |
| 5 | 2 | Width in pixels |
| 7 | 2 | Height in lines |
| 9 | 4 | Color registers. D/E: COLBK, COLPF0, COLPF1, COLPF2 for pixel values 0..3. F: COLPF2 (background), COLPF1 (pixel luminance), 2 bytes unused (0) |
| 13 | 1 | Context template id (see 4.1) |
| 14 | 2 | Bitstream length in bytes |
| 16 | T | Ranking table (size depends on template, see 4.2) |
| 16+T | n | Bitstream |

Width must be a multiple of 4 (D/E) or 8 (F) so rows end on a byte.

## 4. Decoding

### 4.1 Context templates

Neighbours outside the picture read as color 0. `L` = one pixel left, `LL` = two left, `U` = one row up, `UU` = two rows up, `R` = right; `U-LL` = one row up and two left.

| Id | Used for | Neighbours (most significant first) | Contexts |
|---:|----------|-------------------------------------|---------:|
| 0 | D, E | L, U, UL | 4³ = 64 |
| 1 | F | L, LL, U-LL, UL, U, UR, U-RR, UU-L, UU, UU-R (JBIG-like, 10 pixels) | 2¹⁰ = 1024 |

Context number = neighbours read as base-`ncolors` digits in the order listed.

### 4.2 Ranking table

- 4 colors: one byte per context. Bits 7-6 = rank-0 color, 5-4 = rank 1,
  3-2 = rank 2, 1-0 = rank 3. Size 64 bytes for template 0.
- 2 colors: one bit per context (the rank-0 color); the miss color is the
  other one. Bit 7 of byte 0 is context 0. Size 128 bytes for template 1.

### 4.3 Bitstream

Bits are read MSB first.

```
run = gamma() - 1                ; hits before the first miss
for each pixel in row order:
    if run > 0:
        pixel = rank-0 color of its context
        run = run - 1
    else:                        ; a miss
        4 colors: read 1 bit; 0 -> rank 1, 1 -> read 1 more bit: 0 -> rank 2, 1 -> rank 3
        2 colors: no bits; the pixel is the non-rank-0 color
        run = gamma() - 1        ; hits after this miss (may be 0)
```

`gamma()` is Elias gamma: count `k` zero bits up to the first 1, then read
`k` more bits; the value is `2^k + those bits` (always ≥ 1). The largest
run (320 × 200 = 64000 hits, coded as 64001) fits in 16 bits.

A gamma code follows every miss, also after the last pixel, so the decoder
never has to count pixels to know whether to read one. The most common
code after a miss is `1` (run 0), which the 6502 decoder handles inline.
Padding bits at the end of the stream are ignored.

## 5. Quality knob (encoder only)

The lossy front end in `j6p.lossy_simplify` runs two stages before the
ranking table is built:

1. **Majority filter** (from q = 35). A pixel whose 3×3 window holds at most
   `t` pixels of its own color (itself included) is replaced by the window's
   majority color. `t` = 1 for q 35-64 (isolated pixels only), 2 for q 65-89,
   3 for q 90-100.
2. **Bit-driven flips** (from q = 2). Up to 4 passes; each pass rebuilds the
   ranking table and visits every mispredicted pixel. Flipping it to its
   predicted color is kept when

       misses_removed * bits_per_miss > lambda(q) * visual_cost

   where `misses_removed` counts the pixel and every neighbour whose context
   reads it, `bits_per_miss` is the current stream size divided by the miss
   count, and `visual_cost` = 1 + the number of 8-neighbours that share the
   pixel's color (isolated pixels are cheap to change, edges are not).
   `lambda(q) = 12 * (0.4 / 12) ^ ((q - 2) / 98)`, so 12 at q = 2 down to 0.4
   at q = 100. `lambda(1)` is infinite: q = 1 changes nothing.

The final table is built from the simplified picture, so any table the
encoder writes decodes correctly. On the samples, size falls monotonically
with q; q 90-100 currently give the same result.

## 6. Measured size

Bytes for the whole file (header + table + bitstream), and pixels changed.
Raw screen: 7680 bytes for 160×192, 8000 for 320×200.

| Image | q = 1 | q = 25 | q = 50 | q = 75 | q = 100 |
|-------|------:|-------:|-------:|-------:|--------:|
| title (E) | 1168 / 0 | 1132 / 47 | 1041 / 164 | 999 / 324 | 951 / 625 |
| funky-bw (F) | 6177 / 0 | 6021 / 318 | 5078 / 2324 | 3784 / 5721 | 3165 / 8205 |
| cover-e (E) | 1383 / 0 | 1151 / 203 | 1017 / 401 | 866 / 790 | 711 / 1312 |
| witcher3-e (E) | 2414 / 0 | 2285 / 126 | 1848 / 773 | 1588 / 1527 | 1377 / 2170 |

For comparison, lossless deflate on screen bytes in column order: 1239,
6332, 1439 and 2497 bytes.

## 7. 6502 decoder

`asm/j6p_decode.asm` (MADS, 844 bytes of code and tables) plus
`asm/j6p_view.asm`, a viewer that decodes with the screen off and then
builds a display list for D, E or F. `j6p xex picture.j6p view.xex`
assembles the viewer around a picture.

Memory: zero page $80-$A3, row buffers $3000-$33FF, D/E rank tables
$3400-$34FF, F rank table $3800-$3BFF (must be a multiple of $400). All are
equates at the top of the file.

F pixels are kept in the row buffers as 0 or 9, so the same buffer gives
the U row (bit 3) and the UU row (bit 0) without shifting.

Measured in the py65 emulator (cycles / 1.633 MHz, PAL with ANTIC DMA off),
checked byte for byte against `j6p.decode`:

| Picture | Time |
|---------|-----:|
| title, cover-e, witcher3-e (E, any q) | 1.7-1.8 s |
| funky-bw (F) q = 1 / q = 75 | 4.7 s / 4.3 s |
| random noise, worst case: E / F | 2.6 s / 5.3 s |

`tests/test_j6p_6502.py` runs these checks when MADS is available.
