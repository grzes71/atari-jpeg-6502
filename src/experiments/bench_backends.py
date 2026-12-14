"""Compare lossless back ends for the new codec on indexed sample images.

Run:  python src/experiments/bench_backends.py samples/title.png samples/funky-bw.png ...

Every candidate works on the packed screen bytes the Atari actually shows
(2 bits per pixel for ANTIC D/E, 1 bit per pixel for ANTIC F), so the sizes
are directly comparable with the raw screen size.
"""
from __future__ import annotations

import sys
import zlib
from pathlib import Path

import numpy as np
from PIL import Image


# --------------------------------------------------------------------------- input

def load_screen(path: Path) -> tuple[np.ndarray, int, int, int]:
    """Return (packed bytes as 2-D array rows x bytes_per_row, width, height, bpp)."""
    img = Image.open(path)
    if img.mode != "P":
        raise ValueError(f"{path}: expected an indexed PNG, got {img.mode}")
    px = np.asarray(img)
    colors = int(px.max()) + 1
    bpp = 1 if colors <= 2 else 2
    h, w = px.shape
    per_byte = 8 // bpp
    px = px[:, : w - w % per_byte]
    groups = px.reshape(h, -1, per_byte).astype(np.uint16)
    shifts = np.arange(per_byte - 1, -1, -1) * bpp
    packed = (groups << shifts).sum(-1).astype(np.uint8)
    return packed, w, h, bpp


def orders(screen: np.ndarray) -> dict[str, bytes]:
    return {
        "rows": screen.tobytes(),
        "columns": screen.T.copy().tobytes(),
    }


# --------------------------------------------------------------------------- back ends

def rle_size(data: bytes) -> int:
    """Byte RLE: ctrl 0..127 = n+1 literals follow; 128..255 = repeat next byte n-126 times."""
    i, n, out = 0, len(data), 0
    lit = 0
    while i < n:
        run = 1
        while i + run < n and run < 129 and data[i + run] == data[i]:
            run += 1
        if run >= 2:
            if lit:
                out += 1 + lit
                lit = 0
            out += 2
            i += run
        else:
            lit += 1
            i += 1
            if lit == 128:
                out += 1 + lit
                lit = 0
    if lit:
        out += 1 + lit
    return out


def _gamma_bits(v: int) -> int:
    """Elias gamma length in bits for v >= 1."""
    return 2 * v.bit_length() - 1


def lz_parse(data: bytes, window: int = 4096, min_len: int = 2, max_len: int = 255, chain: int = 256):
    """Greedy-with-lazy-step LZ parse; returns a list of ('L', byte) / ('M', offset, length)."""
    n = len(data)
    heads: dict[bytes, list[int]] = {}
    tokens = []
    i = 0

    def best_match(pos: int) -> tuple[int, int]:
        if pos + min_len > n:
            return 0, 0
        key = data[pos : pos + min_len]
        best_len, best_off = 0, 0
        for cand in reversed(heads.get(key, [])[-chain:]):
            off = pos - cand
            if off > window:
                break
            length = 0
            while pos + length < n and length < max_len and data[cand + length] == data[pos + length]:
                length += 1
            if length > best_len:
                best_len, best_off = length, off
        return best_len, best_off

    def insert(pos: int) -> None:
        if pos + min_len <= n:
            heads.setdefault(data[pos : pos + min_len], []).append(pos)

    while i < n:
        length, off = best_match(i)
        if length >= min_len:
            nlen, _ = best_match(i + 1) if i + 1 < n else (0, 0)
            if nlen > length + 1:
                tokens.append(("L", data[i]))
                insert(i)
                i += 1
                continue
            tokens.append(("M", off, length))
            for k in range(length):
                insert(i + k)
            i += length
        else:
            tokens.append(("L", data[i]))
            insert(i)
            i += 1
    return tokens


def lzss_size(data: bytes) -> int:
    """Classic LZSS: 1 flag bit; literal 8 bits; match 12-bit offset + 4-bit length (3..18)."""
    bits = 0
    for t in lz_parse(data, window=4095, min_len=3, max_len=18):
        bits += 9 if t[0] == "L" else 17
    return (bits + 7) // 8


def lz_gamma_size(data: bytes) -> int:
    """LZ with Elias-gamma lengths (ZX0/LZSA-style, still simple on 6502).

    Literal run: flag + gamma(run) + 8 bits per byte.
    Match: flag + gamma(offset high part) + 7 bits offset low + gamma(length - 1).
    """
    bits = 0
    lit_run = 0
    for t in lz_parse(data, window=8191, min_len=2, max_len=255):
        if t[0] == "L":
            lit_run += 1
            continue
        if lit_run:
            bits += 1 + _gamma_bits(lit_run) + 8 * lit_run
            lit_run = 0
        _, off, length = t
        bits += 1 + _gamma_bits(((off - 1) >> 7) + 1) + 7 + _gamma_bits(length - 1)
    if lit_run:
        bits += 1 + _gamma_bits(lit_run) + 8 * lit_run
    return (bits + 7) // 8


def deflate_size(data: bytes) -> int:
    """Raw deflate (zlib level 9, no header); 6502 inflaters exist (~500 bytes of code)."""
    c = zlib.compressobj(9, zlib.DEFLATED, -15, 9)
    return len(c.compress(data) + c.flush())


BACKENDS = {
    "rle": rle_size,
    "lzss": lzss_size,
    "lz-gamma": lz_gamma_size,
    "deflate": deflate_size,
}


# --------------------------------------------------------------------------- tiles

def tile_split(screen: np.ndarray, tile_h: int = 8) -> tuple[bytes, bytes, int]:
    """Cut the screen into 1-byte-wide x tile_h-row tiles; return (dictionary, map, n_unique)."""
    rows, cols = screen.shape
    pad = (-rows) % tile_h
    if pad:
        screen = np.vstack([screen, np.zeros((pad, cols), np.uint8)])
    tiles = screen.reshape(-1, tile_h, cols).transpose(0, 2, 1).reshape(-1, tile_h)
    index: dict[bytes, int] = {}
    tmap = []
    for t in tiles:
        key = t.tobytes()
        if key not in index:
            index[key] = len(index)
        tmap.append(index[key])
    dictionary = b"".join(index.keys())
    if len(index) <= 256:
        map_bytes = bytes(tmap)
    else:
        map_bytes = b"".join(v.to_bytes(2, "little") for v in tmap)
    return dictionary, map_bytes, len(index)


# --------------------------------------------------------------------------- pixel models

TEMPLATE_3 = [(0, -1), (-1, 0), (-1, -1)]
TEMPLATE_10 = [(0, -1), (0, -2), (-1, -2), (-1, -1), (-1, 0), (-1, 1), (-1, 2), (-2, -1), (-2, 0), (-2, 1)]


def _contexts(px: np.ndarray, ncol: int, template) -> np.ndarray:
    h, w = px.shape
    pad = np.zeros((h + 2, w + 4), np.int64)
    pad[2:, 2 : w + 2] = px
    ctx = np.zeros((h, w), np.int64)
    for dy, dx in template:
        ctx = ctx * ncol + pad[2 + dy : 2 + dy + h, 2 + dx : 2 + dx + w]
    return ctx


def context_prediction_size(px: np.ndarray, ncol: int, template) -> int:
    """Static context prediction + gamma-coded runs of correct guesses.

    A table (stored in the file) ranks the colors for every neighbour context.
    The bitstream holds gamma(run of correctly predicted pixels + 1) and, for
    each miss, which other color it was (0 bits for 2 colors, 1-2 bits for 4).
    """
    ctx = _contexts(px, ncol, template).ravel()
    flat = px.ravel()
    nctx = ncol ** len(template)
    freq = np.zeros((nctx, ncol), np.int64)
    np.add.at(freq, (ctx, flat), 1)
    rank = np.argsort(np.argsort(-freq, axis=1, kind="stable"), axis=1)
    ranks = rank[ctx, flat]
    bits = nctx * 8 if ncol == 4 else nctx  # 1 byte (4 x 2 bits) or 1 bit per context
    hits = 0
    for r in ranks:
        if r == 0:
            hits += 1
            continue
        bits += _gamma_bits(hits + 1) + (0 if ncol == 2 else (1 if r == 1 else 2))
        hits = 0
    bits += _gamma_bits(hits + 1)
    return (bits + 7) // 8


def adaptive_context_size(px: np.ndarray, ncol: int, template) -> int:
    """Ideal code length of an adaptive context model (what arithmetic coding would reach)."""
    ctx = _contexts(px, ncol, template).ravel()
    counts: dict[int, list[float]] = {}
    bits = 0.0
    for c, s in zip(ctx.tolist(), px.ravel().tolist()):
        tab = counts.setdefault(c, [0.5] * ncol)
        bits -= np.log2(tab[s] / sum(tab))
        tab[s] += 1
    return int(bits / 8) + 1


def load_pixels(path: Path) -> tuple[np.ndarray, int]:
    px = np.asarray(Image.open(path)).astype(np.int64)
    return px, 2 if px.max() < 2 else 4


# --------------------------------------------------------------------------- report

def main(paths: list[str]) -> int:
    header = f"{'image':<16}{'raw':>6}  " + "".join(f"{b + '/' + o:>17}" for b in BACKENDS for o in ("rows", "columns"))
    print(header)
    totals: dict[str, int] = {}
    tile_lines = []
    for p in paths:
        screen, w, h, bpp = load_screen(Path(p))
        raw = screen.size
        line = f"{Path(p).stem:<16}{raw:>6}  "
        for b, fn in BACKENDS.items():
            for o, data in orders(screen).items():
                size = fn(data)
                totals[f"{b}/{o}"] = totals.get(f"{b}/{o}", 0) + size
                line += f"{size:>11} ({100 * size / raw:3.0f}%)"
        print(line)
        dictionary, tmap, uniq = tile_split(screen)
        sizes = {b: fn(dictionary) + fn(tmap) for b, fn in BACKENDS.items()}
        for b, s in sizes.items():
            totals[f"tiles+{b}"] = totals.get(f"tiles+{b}", 0) + s
        tile_lines.append(
            f"{Path(p).stem:<16}{raw:>6}  unique tiles {uniq:>4}/{len(screen.T.reshape(-1)) // 8:<5}"
            + "".join(f"{'tiles+' + b:>14} {s:>5}" for b, s in sizes.items())
        )
    print()
    print("Tile dictionary (1 byte x 8 rows) + tile map, each part packed separately:")
    for line in tile_lines:
        print(line)
    print()
    print("Pixel context models (row order; 4 colors: 3 neighbours, 2 colors: 10 neighbours):")
    for p in paths:
        px, ncol = load_pixels(Path(p))
        template = TEMPLATE_3 if ncol == 4 else TEMPLATE_10
        pred = context_prediction_size(px, ncol, template)
        adap = adaptive_context_size(px, ncol, template)
        totals["ctx-prediction+runs"] = totals.get("ctx-prediction+runs", 0) + pred
        totals["ctx-adaptive-arith"] = totals.get("ctx-adaptive-arith", 0) + adap
        print(f"{Path(p).stem:<16} prediction+runs {pred:>6}   adaptive arithmetic {adap:>6}")
    print()
    print("Totals over all images (smaller is better):")
    for k, v in sorted(totals.items(), key=lambda kv: kv[1]):
        print(f"  {k:<20}{v:>7}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
