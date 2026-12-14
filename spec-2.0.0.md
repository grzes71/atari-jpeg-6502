# J6P — lossy picture codec for 6502 (spec 2.0.0, draft)

Status: **draft from plan step 1**. It replaces the DCT-based J650 format.
The back end below (context prediction + gamma runs) is the recommended
option from the benchmark in `benchmarks/backends-2026-12-14.txt`; it is
not final until the back end choice is confirmed.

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
remaining = width * height
loop:
    run = gamma() - 1            ; number of hits before the next miss
    output `run` pixels, each = rank-0 color of its context
    if all pixels are output: stop
    4 colors: read 1 bit; 0 -> rank 1, 1 -> read 1 more bit: 0 -> rank 2, 1 -> rank 3
    2 colors: no bits; the pixel is the non-rank-0 color
    output that pixel
```

`gamma()` is Elias gamma: count `k` zero bits up to the first 1, then read
`k` more bits; the value is `2^k + those bits` (always ≥ 1). The largest
run (320 × 200 = 64000 hits, coded as 64001) fits in 16 bits.

The last run may end exactly at the last pixel; the decoder stops as soon as
`remaining` reaches 0 and ignores padding bits.

## 5. Quality knob (encoder only)

The encoder first builds the ranking table from the source picture, then
greedily flips pixels to their predicted color where

    bits_saved(pixel) > lambda(q) * visual_cost(pixel)

`lambda(1) = infinity` (no flips, lossless). `lambda` falls as `q` rises.
`visual_cost` is higher for pixels that belong to straight edges or small
details than for isolated noise and dither pixels. Each flip changes the
contexts of the right and lower neighbours, so the encoder re-checks those.
The exact curve for `lambda(q)` and `visual_cost` is tuned in plan step 2
against the sample images and reported as size vs. changed-pixel count.

## 6. Expected size (lossless, q = 1)

From the benchmark (bytes, raw screen = 7680 for 160×192, 8000 for 320×200):

| Image | Raw | J6P (q = 1) | Deflate (columns) |
|-------|----:|------------:|------------------:|
| title | 7680 | 1152 | 1239 |
| funky-bw | 8000 | 6161 | 6332 |
| cover-e | 7680 | 1367 | 1439 |
| witcher3-e | 7680 | 2398 | 2497 |

## 7. Decoder budget

Per pixel: shift neighbours into the context, one table lookup, decrement
the run counter. Estimated 40-60 cycles per pixel, so about 1.5 s for a
160×192 picture and about 3 s for 320×200, inside the 6 second limit.
This is checked against a real decoder in plan step 3.
