"""Build the 6502 J6P decoder with MADS and run it in the py65 emulator.

Used by the tests to check the 6502 decoder against ``j6p.decode`` and to
measure its speed. MADS is looked up in $MADS, then on PATH.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ASM_DIR = Path(__file__).resolve().parent.parent / "asm"
DECODER_ORG = 0x2000
FILE_ADDR = 0x4000
SCREEN_ADDR = 0x8000
STRIDE = 40
ZP_HDR, ZP_DST, ZP_STRIDE = 0x80, 0x82, 0x84
# PAL Atari: 1.773 MHz; with ANTIC DMA off only memory refresh steals cycles
# (9 per scan line, 312 lines, 50 frames) -> about 1.633 M cycles per second.
PAL_CYCLES_PER_SECOND = 1_773_447 - 9 * 312 * 50


def find_mads() -> str | None:
    path = os.environ.get("MADS")
    if path and Path(path).exists():
        return path
    return shutil.which("mads")


def parse_xex(data: bytes) -> list[tuple[int, bytes]]:
    """Split an Atari binary load file into (address, bytes) segments."""
    segments = []
    i = 0
    while i < len(data):
        if data[i : i + 2] == b"\xff\xff":
            i += 2
        start = data[i] | data[i + 1] << 8
        end = data[i + 2] | data[i + 3] << 8
        i += 4
        segments.append((start, data[i : i + end - start + 1]))
        i += end - start + 1
    return segments


def assemble(source: Path, mads: str | None = None, defines: dict[str, int] | None = None) -> tuple[bytes, dict[str, int]]:
    """Assemble with MADS; return (xex bytes, labels)."""
    mads = mads or find_mads()
    if not mads:
        raise FileNotFoundError("MADS not found (set $MADS or put mads on PATH)")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.xex"
        lab = Path(tmp) / "out.lab"
        cmd = [mads, str(source), f"-o:{out}", f"-t:{lab}", f"-i:{ASM_DIR}"]
        for k, v in (defines or {}).items():
            cmd.append(f"-d:{k}={v}")
        result = subprocess.run(cmd, capture_output=True, text=True, cwd=source.parent)
        if result.returncode != 0 or not out.exists():
            raise RuntimeError(f"MADS failed:\n{result.stdout}\n{result.stderr}")
        labels = {}
        for line in lab.read_text(errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 3:
                try:
                    labels[parts[2].upper()] = int(parts[1], 16)
                except ValueError:
                    pass
        return out.read_bytes(), labels


def build_decoder(mads: str | None = None) -> tuple[bytes, dict[str, int]]:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "harness.asm"
        src.write_text(f'            org ${DECODER_ORG:04X}\n            icl "j6p_decode.asm"\n')
        return assemble(src, mads)


@dataclass
class RunResult:
    screen: bytes
    cycles: int
    ok: bool

    @property
    def seconds(self) -> float:
        return self.cycles / PAL_CYCLES_PER_SECOND


def run_decoder(xex: bytes, labels: dict[str, int], j6p_file: bytes, screen_bytes: int, max_cycles: int = 40_000_000) -> RunResult:
    from py65.devices.mpu6502 import MPU

    mpu = MPU()
    mem = mpu.memory
    for addr, chunk in parse_xex(xex):
        mem[addr : addr + len(chunk)] = list(chunk)
    mem[FILE_ADDR : FILE_ADDR + len(j6p_file)] = list(j6p_file)
    for i in range(screen_bytes):
        mem[SCREEN_ADDR + i] = 0
    mem[ZP_HDR], mem[ZP_HDR + 1] = FILE_ADDR & 0xFF, FILE_ADDR >> 8
    mem[ZP_DST], mem[ZP_DST + 1] = SCREEN_ADDR & 0xFF, SCREEN_ADDR >> 8
    mem[ZP_STRIDE] = STRIDE
    # stub: JSR j6p_decode ; then spin at a known address
    stub = 0x0600
    entry = labels["J6P_DECODE"]
    mem[stub : stub + 6] = [0x20, entry & 0xFF, entry >> 8, 0x4C, (stub + 3) & 0xFF, (stub + 3) >> 8]
    mpu.pc = stub
    mpu.sp = 0xFF
    start = mpu.processorCycles
    while mpu.pc != stub + 3:
        mpu.step()
        if mpu.processorCycles - start > max_cycles:
            raise RuntimeError("decoder did not finish")
    cycles = mpu.processorCycles - start
    ok = not (mpu.p & mpu.CARRY)
    return RunResult(bytes(mem[SCREEN_ADDR : SCREEN_ADDR + screen_bytes]), cycles, ok)


def pack_screen(pixels: np.ndarray, ncolors: int, stride: int = STRIDE) -> bytes:
    """Pack pixels the way the decoder writes them: MSB first, `stride` bytes per line."""
    bpp = 2 if ncolors == 4 else 1
    per = 8 // bpp
    h, w = pixels.shape
    groups = pixels.reshape(h, w // per, per).astype(np.uint16)
    shifts = np.arange(per - 1, -1, -1) * bpp
    rows = (groups << shifts).sum(-1).astype(np.uint8)
    out = np.zeros((h, stride), np.uint8)
    out[:, : rows.shape[1]] = rows
    return out.tobytes()


def build_viewer(j6p_file: bytes, mads: str | None = None) -> tuple[bytes, dict[str, int]]:
    """Assemble asm/j6p_view.asm with the given picture; return (xex, labels)."""
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("j6p_view.asm", "j6p_decode.asm"):
            shutil.copy(ASM_DIR / name, Path(tmp) / name)
        (Path(tmp) / "picture.j6p").write_bytes(j6p_file)
        return assemble(Path(tmp) / "j6p_view.asm", mads)


def run_viewer(xex: bytes, labels: dict[str, int], max_cycles: int = 40_000_000):
    """Run the viewer in py65 until it reaches its idle loop; return the MPU and cycles."""
    from py65.devices.mpu6502 import MPU

    mpu = MPU()
    for addr, chunk in parse_xex(xex):
        mpu.memory[addr : addr + len(chunk)] = list(chunk)
    mpu.pc = labels["MAIN"]
    mpu.sp = 0xFF
    stop = {labels["FOREVER"], labels["HALT"]}
    start = mpu.processorCycles
    while mpu.pc not in stop:
        mpu.step()
        if mpu.processorCycles - start > max_cycles:
            raise RuntimeError("viewer did not finish")
    return mpu, mpu.processorCycles - start
