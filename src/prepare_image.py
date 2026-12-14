"""Convert an arbitrary RGB picture into an indexed PNG the codec accepts.

ANTIC D/E: 4 colors, up to 160x192.  ANTIC F: 2 colors, up to 320x200.

Steps:
1. Box-filter downscale to the target size.
2. k-means in CIE Lab space to pick the best ``n`` colors for this picture.
3. Snap each color to the nearest Atari hardware color (128 even color values).
4. Map every pixel to the nearest of those colors (optionally with ordered
   dithering, which looks smoother but compresses worse).

The output PNG palette holds the Atari RGB values, and the Atari color
register bytes are stored in a ``atari_colors`` PNG text chunk.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, PngImagePlugin

from rgb2a8.atari_palette import REAL_PALETTE

MODES = {
    "D": (160, 96, 4),
    "E": (160, 192, 4),
    "F": (320, 200, 2),
}

BAYER4 = np.array(
    [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], dtype=np.float64
) / 16.0 - 0.5


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Vectorised sRGB (0..255, shape (..., 3)) to CIE Lab (D65)."""
    c = rgb.astype(np.float64) / 255.0
    c = np.where(c > 0.04045, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    m = np.array(
        [[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]]
    )
    xyz = c @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16.0 / 116.0)
    lab_l = 116.0 * f[..., 1] - 16.0
    lab_a = 500.0 * (f[..., 0] - f[..., 1])
    lab_b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([lab_l, lab_a, lab_b], axis=-1)


def atari_colors() -> tuple[np.ndarray, np.ndarray]:
    """Return (register values, RGB array) for the 128 distinct Atari colors."""
    regs = np.arange(0, 256, 2)
    rgb = np.array(
        [[(REAL_PALETTE[r] >> 16) & 0xFF, (REAL_PALETTE[r] >> 8) & 0xFF, REAL_PALETTE[r] & 0xFF] for r in regs],
        dtype=np.uint8,
    )
    return regs, rgb


def kmeans(points: np.ndarray, weights: np.ndarray, k: int, iterations: int = 50, seed: int = 0) -> np.ndarray:
    """Weighted k-means with k-means++ seeding; deterministic for a fixed seed."""
    rng = np.random.default_rng(seed)
    centers = [points[weights.argmax()]]
    for _ in range(1, k):
        d = np.min(((points[:, None, :] - np.array(centers)[None]) ** 2).sum(-1), axis=1) * weights
        centers.append(points[rng.choice(len(points), p=d / d.sum())])
    centers = np.array(centers)
    for _ in range(iterations):
        labels = ((points[:, None, :] - centers[None]) ** 2).sum(-1).argmin(1)
        new = np.array(
            [
                np.average(points[labels == i], axis=0, weights=weights[labels == i])
                if np.any(labels == i)
                else centers[i]
                for i in range(k)
            ]
        )
        if np.allclose(new, centers):
            break
        centers = new
    return centers


def choose_palette(lab_pixels: np.ndarray, n: int) -> tuple[list[int], np.ndarray]:
    """Pick ``n`` distinct Atari colors for the picture, sorted dark to light."""
    regs, rgb = atari_colors()
    pal_lab = srgb_to_lab(rgb)
    # Cluster distinct colors (rounded to 2 Lab units) weighted by the square
    # root of their pixel count, so a large flat background cannot take two
    # palette slots away from small but important details (highlights, text).
    rounded = np.round(lab_pixels.reshape(-1, 3) / 2.0) * 2.0
    unique, counts = np.unique(rounded, axis=0, return_counts=True)
    weights = np.sqrt(counts)
    centers = kmeans(unique, weights, n)
    chosen: list[int] = []
    for c in centers:
        order = ((pal_lab - c) ** 2).sum(-1).argsort()
        idx = next(i for i in order if i not in chosen)
        chosen.append(int(idx))
    # Refine directly in the Atari palette: swap one slot at a time for the
    # hardware color that lowers the weighted error most, until stable.
    dist = ((unique[:, None, :] - pal_lab[None]) ** 2).sum(-1)

    def cost(sel: list[int]) -> float:
        return float((dist[:, sel].min(1) * weights).sum())

    best = cost(chosen)
    improved = True
    while improved:
        improved = False
        for slot in range(n):
            for cand in range(len(regs)):
                if cand in chosen:
                    continue
                trial = chosen[:slot] + [cand] + chosen[slot + 1 :]
                c = cost(trial)
                if c < best - 1e-9:
                    best, chosen, improved = c, trial, True
    chosen.sort(key=lambda i: (pal_lab[i, 0], regs[i]))
    return [int(regs[i]) for i in chosen], rgb[chosen]


def convert(src: Image.Image, mode: str = "E", dither: bool = False) -> tuple[Image.Image, list[int]]:
    width, height, ncolors = MODES[mode]
    img = src.convert("RGB").resize((width, height), Image.BOX)
    lab = srgb_to_lab(np.asarray(img))
    registers, pal_rgb = choose_palette(lab, ncolors)
    pal_lab = srgb_to_lab(pal_rgb)
    if dither:
        # Ordered dither along lightness: nudge L by a threshold scaled to the
        # spacing between palette lightness values.
        spread = np.diff(np.sort(pal_lab[:, 0])).mean() if ncolors > 1 else 0.0
        ty = np.arange(height)[:, None] % 4
        tx = np.arange(width)[None, :] % 4
        lab = lab.copy()
        lab[..., 0] += BAYER4[ty, tx] * spread
    dist = ((lab[:, :, None, :] - pal_lab[None, None]) ** 2).sum(-1)
    indices = dist.argmin(-1).astype(np.uint8)
    out = Image.fromarray(indices, mode="P")
    flat = pal_rgb.reshape(-1).tolist()
    out.putpalette(flat + [0] * (768 - len(flat)))
    return out, registers


def save(image: Image.Image, registers: list[int], path: Path) -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("atari_colors", ",".join(f"0x{r:02X}" for r in registers))
    image.save(path, pnginfo=info, bits=2 if len(registers) <= 4 else 8)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mode", choices=sorted(MODES), default="E")
    parser.add_argument("--dither", action="store_true", help="ordered 4x4 dithering (compresses worse)")
    args = parser.parse_args(argv)
    image, registers = convert(Image.open(args.input), args.mode, args.dither)
    save(image, registers, args.output)
    print(f"{args.output}: {image.size[0]}x{image.size[1]} mode {args.mode}, colors {registers}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
