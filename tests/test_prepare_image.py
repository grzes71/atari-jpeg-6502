import numpy as np
from PIL import Image

from prepare_image import MODES, convert


def _gradient(w=320, h=384):
    x = np.linspace(0, 255, w, dtype=np.uint8)
    rgb = np.stack([np.tile(x, (h, 1)), np.tile(x[::-1], (h, 1)), np.full((h, w), 90, np.uint8)], -1)
    return Image.fromarray(rgb, "RGB")


def test_mode_e_gives_160x192_four_colors():
    img, regs = convert(_gradient(), "E")
    assert img.mode == "P" and img.size == (160, 192)
    assert len(regs) == 4 and len(set(regs)) == 4
    assert np.asarray(img).max() <= 3
    assert all(r % 2 == 0 and 0 <= r <= 254 for r in regs)


def test_mode_f_gives_320x200_two_colors():
    img, regs = convert(_gradient(), "F")
    assert img.size == MODES["F"][:2]
    assert len(regs) == 2
    assert np.asarray(img).max() <= 1


def test_conversion_is_deterministic():
    a, ra = convert(_gradient(), "E")
    b, rb = convert(_gradient(), "E")
    assert ra == rb
    assert np.array_equal(np.asarray(a), np.asarray(b))
