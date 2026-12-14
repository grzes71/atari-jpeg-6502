"""J6P codec: lossy picture compression for ANTIC D/E/F, decodable on a 6502.

The format is described in ``spec-2.0.0.md``.  In short: each pixel is
predicted from already decoded neighbours through a ranking table stored in
the file; the bitstream holds Elias-gamma runs of correct predictions and,
for each miss, which other color it was.  Lossy coding (quality > 1) flips
pixels to their predicted color where that saves enough bits.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

MAGIC = b"J6P1"
HEADER = struct.Struct("<4sBHH4sBH")  # magic, mode, width, height, colors, template, stream length

MODES = {
    # mode: (ANTIC byte, colors, max width, max height, template id)
    "D": (0x0D, 4, 160, 96, 0),
    "E": (0x0E, 4, 160, 192, 0),
    "F": (0x0F, 2, 320, 200, 1),
}
MODE_BY_BYTE = {v[0]: k for k, v in MODES.items()}

TEMPLATES = {
    0: [(0, -1), (-1, 0), (-1, -1)],
    1: [(0, -1), (0, -2), (-1, -2), (-1, -1), (-1, 0), (-1, 1), (-1, 2), (-2, -1), (-2, 0), (-2, 1)],
}


class J6PError(ValueError):
    pass


@dataclass
class Picture:
    mode: str
    pixels: np.ndarray  # (height, width) uint8 color indices
    colors: list[int]  # Atari color register bytes, one per color index

    @property
    def ncolors(self) -> int:
        return MODES[self.mode][1]


# --------------------------------------------------------------------------- bits

class BitWriter:
    def __init__(self) -> None:
        self.out = bytearray()
        self.acc = 0
        self.n = 0

    def bit(self, b: int) -> None:
        self.acc = (self.acc << 1) | (b & 1)
        self.n += 1
        if self.n == 8:
            self.out.append(self.acc)
            self.acc = self.n = 0

    def bits(self, value: int, count: int) -> None:
        for i in range(count - 1, -1, -1):
            self.bit(value >> i)

    def gamma(self, value: int) -> None:
        if value < 1:
            raise ValueError("gamma code needs value >= 1")
        k = value.bit_length() - 1
        self.bits(0, k)
        self.bits(value, k + 1)

    def getvalue(self) -> bytes:
        if self.n:
            return bytes(self.out) + bytes([self.acc << (8 - self.n)])
        return bytes(self.out)


class BitReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def bit(self) -> int:
        byte = self.pos >> 3
        if byte >= len(self.data):
            raise J6PError("bitstream ended early")
        b = (self.data[byte] >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return b

    def gamma(self) -> int:
        k = 0
        while self.bit() == 0:
            k += 1
            if k > 24:
                raise J6PError("corrupt gamma code")
        v = 1
        for _ in range(k):
            v = (v << 1) | self.bit()
        return v


def gamma_bits(value: int) -> int:
    return 2 * value.bit_length() - 1


# --------------------------------------------------------------------------- model

def contexts(pixels: np.ndarray, ncolors: int, template_id: int) -> np.ndarray:
    """Context number for every pixel (neighbours outside the picture read as 0)."""
    h, w = pixels.shape
    pad = np.zeros((h + 2, w + 4), np.int64)
    pad[2:, 2 : w + 2] = pixels
    ctx = np.zeros((h, w), np.int64)
    for dy, dx in TEMPLATES[template_id]:
        ctx = ctx * ncolors + pad[2 + dy : 2 + dy + h, 2 + dx : 2 + dx + w]
    return ctx


def build_ranking(pixels: np.ndarray, ncolors: int, template_id: int) -> np.ndarray:
    """rank_table[ctx] = colors ordered most to least frequent (ties: lower index first)."""
    nctx = ncolors ** len(TEMPLATES[template_id])
    ctx = contexts(pixels, ncolors, template_id).ravel()
    freq = np.zeros((nctx, ncolors), np.int64)
    np.add.at(freq, (ctx, pixels.ravel().astype(np.int64)), 1)
    # Unused contexts: predict the context's left neighbour (digit 0 of the
    # template), which is the most likely guess and keeps the table stable.
    left = (np.arange(nctx) // ncolors ** (len(TEMPLATES[template_id]) - 1)) % ncolors
    freq[np.arange(nctx), left] += freq.sum(1) == 0
    return np.argsort(-freq, axis=1, kind="stable").astype(np.uint8)


def pack_table(ranking: np.ndarray, ncolors: int) -> bytes:
    if ncolors == 4:
        return bytes(int((r[0] << 6) | (r[1] << 4) | (r[2] << 2) | r[3]) for r in ranking)
    bits = BitWriter()
    for r in ranking:
        bits.bit(int(r[0]))
    return bits.getvalue()


def unpack_table(data: bytes, ncolors: int, nctx: int) -> np.ndarray:
    if ncolors == 4:
        return np.array([[(b >> 6) & 3, (b >> 4) & 3, (b >> 2) & 3, b & 3] for b in data[:nctx]], np.uint8)
    out = np.zeros((nctx, 2), np.uint8)
    for i in range(nctx):
        top = (data[i >> 3] >> (7 - (i & 7))) & 1
        out[i] = (top, 1 - top)
    return out


def table_size(ncolors: int, template_id: int) -> int:
    nctx = ncolors ** len(TEMPLATES[template_id])
    return nctx if ncolors == 4 else (nctx + 7) // 8


# --------------------------------------------------------------------------- encode / decode

def encode_stream(pixels: np.ndarray, ranking: np.ndarray, ncolors: int, template_id: int) -> bytes:
    ctx = contexts(pixels, ncolors, template_id).ravel()
    inverse = np.argsort(ranking, axis=1)  # inverse[ctx, color] = rank
    ranks = inverse[ctx, pixels.ravel()]
    # gamma(run + 1) of the first run, then for every miss: its color bits
    # followed by gamma(run + 1) of the run after it (possibly 0).
    out = BitWriter()
    run = 0
    pending = []  # color bits of the miss that ends the previous run
    for r in ranks.tolist():
        if r == 0:
            run += 1
            continue
        for b in pending:
            out.bit(b)
        out.gamma(run + 1)
        run = 0
        if ncolors == 4:
            pending = [0] if r == 1 else [1, r - 2]
        else:
            pending = []
    for b in pending:
        out.bit(b)
    out.gamma(run + 1)
    return out.getvalue()


def encode(picture: Picture, quality: int = 1) -> bytes:
    """Encode a picture. quality 1 = lossless, 100 = most lossy."""
    validate(picture)
    pixels = picture.pixels
    if quality > 1:
        pixels = lossy_simplify(picture, quality).pixels
    antic, ncolors, _, _, template_id = MODES[picture.mode]
    ranking = build_ranking(pixels, ncolors, template_id)
    stream = encode_stream(pixels, ranking, ncolors, template_id)
    colors = bytes((list(picture.colors) + [0, 0, 0, 0])[:4])
    h, w = pixels.shape
    if len(stream) > 0xFFFF:
        raise J6PError("bitstream too long")
    header = HEADER.pack(MAGIC, antic, w, h, colors, template_id, len(stream))
    return header + pack_table(ranking, ncolors) + stream


def decode(data: bytes) -> Picture:
    """Reference decoder: does exactly what the 6502 decoder does."""
    if len(data) < HEADER.size:
        raise J6PError("file too short")
    magic, antic, w, h, colors, template_id, length = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise J6PError("not a J6P file")
    if antic not in MODE_BY_BYTE or template_id not in TEMPLATES:
        raise J6PError("unsupported mode or template")
    mode = MODE_BY_BYTE[antic]
    ncolors = MODES[mode][1]
    template = TEMPLATES[template_id]
    nctx = ncolors ** len(template)
    tsize = table_size(ncolors, template_id)
    table_start = HEADER.size
    stream_start = table_start + tsize
    if len(data) < stream_start + length:
        raise J6PError("file truncated")
    ranking = unpack_table(data[table_start:stream_start], ncolors, nctx).tolist()
    bits = BitReader(data[stream_start : stream_start + length])

    pad = [[0] * (w + 4) for _ in range(h + 2)]  # 2 rows above, 2 columns each side
    total = w * h
    run = bits.gamma() - 1
    for i in range(total):
        y, x = divmod(i, w)
        c = 0
        for dy, dx in template:
            c = c * ncolors + pad[y + 2 + dy][x + 2 + dx]
        if run > 0:
            value = ranking[c][0]
            run -= 1
        else:
            if ncolors == 4:
                r = 1 if bits.bit() == 0 else 2 + bits.bit()
            else:
                r = 1
            value = ranking[c][r]
            run = bits.gamma() - 1
        pad[y + 2][x + 2] = value
    pixels = np.array([row[2 : w + 2] for row in pad[2:]], np.uint8)
    ncol_regs = list(colors[:ncolors])
    return Picture(mode, pixels, ncol_regs)


# --------------------------------------------------------------------------- lossy front end

def quality_to_lambda(quality: int) -> float:
    """Bits a flip must save per unit of visual cost. Infinite at quality 1."""
    if quality <= 1:
        return math.inf
    q = min(max(quality, 1), 100)
    return 12.0 * (0.4 / 12.0) ** ((q - 2) / 98.0)


def _visual_cost(pixels: np.ndarray, y: int, x: int) -> float:
    """How visible a change at (y, x) is: number of 8-neighbours sharing its color, plus 1."""
    h, w = pixels.shape
    v = pixels[y, x]
    same = 0
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if (dy or dx) and 0 <= y + dy < h and 0 <= x + dx < w and pixels[y + dy, x + dx] == v:
                same += 1
    return 1.0 + same


def majority_threshold(quality: int) -> int:
    """Pixels whose 3x3 window holds at most this many of their own color get
    replaced by the window's majority color before the bit-driven flips.
    0 disables the filter."""
    if quality < 35:
        return 0
    if quality < 65:
        return 1  # isolated single pixels only
    if quality < 90:
        return 2
    return 3


def majority_filter(pixels: np.ndarray, ncolors: int, threshold: int) -> np.ndarray:
    if threshold <= 0:
        return pixels
    h, w = pixels.shape
    pad = np.pad(pixels, 1, mode="edge")
    counts = np.zeros((ncolors, h, w), np.int64)
    for dy in range(3):
        for dx in range(3):
            win = pad[dy : dy + h, dx : dx + w]
            for c in range(ncolors):
                counts[c] += win == c
    majority = counts.argmax(0)
    own = np.take_along_axis(counts, pixels[None].astype(np.int64), 0)[0]
    out = pixels.copy()
    sel = (own <= threshold) & (counts.max(0) > own)
    out[sel] = majority[sel]
    return out


def lossy_simplify(picture: Picture, quality: int, passes: int = 4) -> Picture:
    """Flip mispredicted pixels to their predicted color where it pays off.

    A miss costs about ``bits_per_miss`` (gamma code of the run it ends plus
    the color bits). A flip is accepted when the misses it removes, counted
    over every pixel whose context includes it, are worth more bits than
    ``lambda(quality) * visual_cost``.
    """
    lam = quality_to_lambda(quality)
    if math.isinf(lam):
        return picture
    _, ncolors, _, _, template_id = MODES[picture.mode]
    template = TEMPLATES[template_id]
    pixels = majority_filter(picture.pixels.astype(np.int64), ncolors, majority_threshold(quality))
    h, w = pixels.shape
    dependents = [(-dy, -dx) for dy, dx in template]  # pixels whose context reads (y, x)

    for _ in range(passes):
        ranking = build_ranking(pixels, ncolors, template_id)
        stream_bits = len(encode_stream(pixels, ranking, ncolors, template_id)) * 8
        ctx = contexts(pixels, ncolors, template_id)
        pred = ranking[ctx, 0]
        misses = int((pred != pixels).sum())
        if misses == 0:
            break
        bits_per_miss = stream_bits / misses
        changed = 0

        def predicted(yy: int, xx: int) -> int:
            c = 0
            for dy, dx in template:
                ny, nx = yy + dy, xx + dx
                c = c * ncolors + (pixels[ny, nx] if 0 <= ny < h and 0 <= nx < w else 0)
            return int(ranking[c, 0])

        candidates = np.argwhere(pred != pixels)
        for y, x in candidates.tolist():
            target = predicted(y, x)
            old = int(pixels[y, x])
            if target == old:
                continue
            affected = [(y + dy, x + dx) for dy, dx in dependents if 0 <= y + dy < h and 0 <= x + dx < w]
            before = 1 + sum(predicted(a, b) != pixels[a, b] for a, b in affected)
            cost = _visual_cost(pixels, y, x)
            pixels[y, x] = target
            after = sum(predicted(a, b) != pixels[a, b] for a, b in affected)
            gain = (before - after) * bits_per_miss
            if gain > lam * cost:
                changed += 1
            else:
                pixels[y, x] = old
        if changed == 0:
            break
    return Picture(picture.mode, pixels.astype(np.uint8), list(picture.colors))


# --------------------------------------------------------------------------- PNG I/O

def validate(picture: Picture) -> None:
    if picture.mode not in MODES:
        raise J6PError(f"mode must be one of {sorted(MODES)}")
    _, ncolors, max_w, max_h, _ = MODES[picture.mode]
    h, w = picture.pixels.shape
    per_byte = 4 if ncolors == 4 else 8
    if not (0 < w <= max_w and 0 < h <= max_h):
        raise J6PError(f"mode {picture.mode} allows at most {max_w}x{max_h}, got {w}x{h}")
    if w % per_byte:
        raise J6PError(f"width must be a multiple of {per_byte} in mode {picture.mode}")
    if int(picture.pixels.max()) >= ncolors:
        raise J6PError(f"mode {picture.mode} allows {ncolors} colors, image uses index {int(picture.pixels.max())}")


def _nearest_atari(rgb: tuple[int, int, int]) -> int:
    from prepare_image import atari_colors, srgb_to_lab

    regs, pal = atari_colors()
    lab = srgb_to_lab(np.array(rgb, np.uint8)[None])
    return int(regs[((srgb_to_lab(pal) - lab) ** 2).sum(-1).argmin()])


def load_png(path: str | Path, mode: str | None = None) -> Picture:
    """Load an indexed PNG. Mode defaults to E for <=4 colors at <=160 wide, else F."""
    img = Image.open(path)
    if img.mode not in ("P", "L", "1"):
        raise J6PError(f"{path}: expected an indexed PNG (convert it with `j6p prepare`), got {img.mode}")
    pixels = np.asarray(img.convert("P") if img.mode == "1" else img).astype(np.uint8)
    if img.mode == "1":
        pixels = (pixels > 0).astype(np.uint8)
    if mode is None:
        mode = "F" if pixels.max() < 2 and pixels.shape[1] > 160 else "E"
    ncolors = MODES[mode][1]
    text = img.info.get("atari_colors")
    if text:
        colors = [int(v, 0) for v in text.split(",")][:ncolors]
    else:
        pal = img.getpalette() or list(range(0, 256, 85)) * 3
        colors = [_nearest_atari(tuple(pal[3 * i : 3 * i + 3])) for i in range(ncolors)]
    colors += [0] * (ncolors - len(colors))
    picture = Picture(mode, pixels, colors)
    validate(picture)
    return picture


def save_png(picture: Picture, path: str | Path, scale: int = 1) -> None:
    """Save a picture as indexed PNG with the Atari colors (optionally scaled for viewing)."""
    from prepare_image import atari_colors

    regs, pal = atari_colors()
    lookup = {int(r): pal[i] for i, r in enumerate(regs)}
    flat: list[int] = []
    for c in picture.colors:
        flat += [int(v) for v in lookup.get(c & 0xFE, (0, 0, 0))]
    img = Image.fromarray(picture.pixels, "P")
    img.putpalette(flat + [0] * (768 - len(flat)))
    if scale > 1:
        # ANTIC D/E pixels are twice as wide as they are tall.
        xs = scale * (2 if picture.mode in "DE" else 1)
        ys = scale * (2 if picture.mode == "D" else 1)
        img = img.resize((img.width * xs, img.height * ys), Image.NEAREST)
    img.save(path)
