from pathlib import Path

import numpy as np
import pytest

import j6p
from j6p_cli import main as cli_main

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
SAMPLE_FILES = ["title.png", "funky-bw.png", "cover-e.png", "witcher3-e.png"]


def _random_picture(mode: str, seed: int = 1) -> j6p.Picture:
    _, ncolors, w, h, _ = j6p.MODES[mode]
    rng = np.random.default_rng(seed)
    # blocky noise: compressible but with plenty of misses
    small = rng.integers(0, ncolors, (h // 4 + 1, w // 4 + 1), dtype=np.uint8)
    px = np.kron(small, np.ones((4, 4), np.uint8))[:h, :w]
    flips = rng.random((h, w)) < 0.05
    px[flips] = rng.integers(0, ncolors, int(flips.sum()), dtype=np.uint8)
    return j6p.Picture(mode, px, [0, 2, 4, 6][:ncolors])


@pytest.mark.parametrize("mode", ["D", "E", "F"])
def test_lossless_roundtrip_is_bit_exact(mode):
    pic = _random_picture(mode)
    out = j6p.decode(j6p.encode(pic, 1))
    assert out.mode == mode
    assert out.colors == pic.colors
    assert np.array_equal(out.pixels, pic.pixels)


@pytest.mark.parametrize("name", SAMPLE_FILES)
def test_samples_lossless_and_lossy(name):
    pic = j6p.load_png(SAMPLES / name)
    sizes = {}
    for q in (1, 50, 100):
        data = j6p.encode(pic, q)
        sizes[q] = len(data)
        out = j6p.decode(data)
        assert out.pixels.shape == pic.pixels.shape
        if q == 1:
            assert np.array_equal(out.pixels, pic.pixels)
    assert sizes[1] > sizes[50] > sizes[100]


def test_uniform_picture_is_tiny():
    pic = j6p.Picture("E", np.zeros((192, 160), np.uint8), [0, 2, 4, 6])
    data = j6p.encode(pic, 1)
    assert len(data) < j6p.HEADER.size + 64 + 8
    assert np.array_equal(j6p.decode(data).pixels, pic.pixels)


def test_last_pixel_miss_and_first_pixel_miss():
    px = np.zeros((8, 8), np.uint8)
    px[0, 0] = 3
    px[7, 7] = 2
    pic = j6p.Picture("E", px, [0, 2, 4, 6])
    assert np.array_equal(j6p.decode(j6p.encode(pic, 1)).pixels, px)


@pytest.mark.parametrize(
    "mode, shape, maxval",
    [("E", (192, 164), 3), ("E", (193, 160), 3), ("F", (200, 320), 2), ("E", (10, 6), 3)],
)
def test_validation_rejects_bad_input(mode, shape, maxval):
    px = np.zeros(shape, np.uint8)
    px[0, 0] = maxval
    with pytest.raises(j6p.J6PError):
        j6p.encode(j6p.Picture(mode, px, [0, 2, 4, 6]))


def test_decoder_rejects_garbage():
    with pytest.raises(j6p.J6PError):
        j6p.decode(b"NOPE" + bytes(40))
    good = j6p.encode(_random_picture("E"), 1)
    with pytest.raises(j6p.J6PError):
        j6p.decode(good[:-50])


def test_quality_one_never_changes_pixels():
    pic = _random_picture("F", seed=7)
    assert j6p.lossy_simplify(pic, 1) is pic


def test_cli_encode_decode(tmp_path):
    out = tmp_path / "t.j6p"
    png = tmp_path / "t.png"
    assert cli_main(["encode", str(SAMPLES / "title.png"), str(out), "-q", "40"]) == 0
    assert cli_main(["decode", str(out), str(png)]) == 0
    assert png.exists()
    assert cli_main(["encode", str(SAMPLES / "cover.png"), str(out)]) == 1  # RGB input is refused
