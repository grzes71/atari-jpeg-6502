"""6502 decoder vs. Python reference. Needs MADS ($MADS or on PATH); skipped otherwise."""
from pathlib import Path

import numpy as np
import pytest

import j6p
import j6p_6502 as A

pytestmark = pytest.mark.skipif(A.find_mads() is None, reason="MADS assembler not available")

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture(scope="module")
def decoder():
    return A.build_decoder()


def _check(decoder, pic, quality=1):
    xex, labels = decoder
    data = j6p.encode(pic, quality)
    ref = j6p.decode(data)
    expected = A.pack_screen(ref.pixels, ref.ncolors)
    result = A.run_decoder(xex, labels, data, len(expected))
    assert result.ok
    assert result.screen == expected
    return result


@pytest.mark.parametrize(
    "name, quality",
    [("title.png", 1), ("cover-e.png", 50), ("witcher3-e.png", 100), ("funky-bw.png", 1), ("funky-bw.png", 75)],
)
def test_samples_match_and_fit_time_limit(decoder, name, quality):
    result = _check(decoder, j6p.load_png(SAMPLES / name), quality)
    assert result.seconds < 6.0


@pytest.mark.parametrize("mode, shape", [("F", (200, 320)), ("E", (192, 160)), ("D", (96, 160)), ("F", (50, 96)), ("E", (7, 12))])
def test_random_noise_worst_case(decoder, mode, shape):
    ncolors = j6p.MODES[mode][1]
    px = np.random.default_rng(3).integers(0, ncolors, shape).astype(np.uint8)
    result = _check(decoder, j6p.Picture(mode, px, [0, 2, 4, 6][:ncolors]))
    assert result.seconds < 6.0


def test_rejects_non_j6p(decoder):
    xex, labels = decoder
    result = A.run_decoder(xex, labels, b"JUNK" + bytes(60), 40)
    assert not result.ok


def test_viewer_builds_screen_and_display_list():
    pic = j6p.load_png(SAMPLES / "witcher3-e.png")
    data = j6p.encode(pic, 50)
    ref = j6p.decode(data)
    xex, labels = A.build_viewer(data)
    mpu, _ = A.run_viewer(xex, labels)
    mem = mpu.memory
    assert mpu.pc == labels["FOREVER"]
    assert bytes(mem[0x8010 : 0x8010 + 192 * 40]) == A.pack_screen(ref.pixels, 4)
    assert list(mem[0x7F00:0x7F06]) == [0x70, 0x70, 0x70, 0x4E, 0x10, 0x80]
    assert [mem[0x2C8], mem[0x2C4], mem[0x2C5], mem[0x2C6]] == pic.colors
