#!/usr/bin/env python3
"""Goal 16 Sprint 16A host tests for real FAT16 ci_kernel_check.py and boot_a+boot_b check_gpt()."""
from __future__ import annotations

import gzip
import pathlib
import struct
import sys
import tempfile
import types
import zlib

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "tools"), str(REPO / "tools" / "device"), str(REPO / "tools" / "legacy-workbench"), str(REPO / "scripts")]

if "serial" not in sys.modules:
    try:
        import serial  # noqa: F401
    except ModuleNotFoundError:
        sys.modules["serial"] = types.SimpleNamespace(SerialException=OSError, Serial=object)

import ci_kernel_check as ck  # noqa: E402
import flash_verified_boot as fvb  # noqa: E402
from fat16_payload import PayloadFat  # noqa: E402


def _make_fake_boot_img(toml_text: str, corrupt_fat2: bool = False) -> bytes:
    fb = PayloadFat()
    d_efi = fb.directory(0, "EFI")
    d_ux = fb.directory(d_efi, "UniXNU")
    fb.file(d_ux, "unixnu.toml", toml_text.encode("utf-8"))
    fat_b = bytearray(fb.finish())
    if corrupt_fat2:
        bps = struct.unpack_from("<H", fat_b, 11)[0]
        res = struct.unpack_from("<H", fat_b, 14)[0]
        spf = struct.unpack_from("<H", fat_b, 22)[0]
        fat_b[res * bps + spf * bps + 10] ^= 0xFF
    payload = gzip.compress(bytes(0x400080) + bytes(fat_b), compresslevel=1, mtime=0)
    hdr = bytearray(4096)
    hdr[:8] = b"ANDROID!"
    struct.pack_into("<I", hdr, 8, len(payload))
    return bytes(hdr) + payload


def test_ci_fat16_gate() -> None:
    good_toml = (
        '[boot]\ntimeout = 8\ndefault = "xnu"\n\n'
        '[[entry]]\nid = "xnu"\nargs = "-v elden-gop-console elden-audio=0 efcc=0 elden-dpu-panel-off=0 elden-dt2w-fix=1 elden-bt-le-fix=1"\n'
    )
    with tempfile.TemporaryDirectory() as td:
        p_good = pathlib.Path(td) / "good.img"
        p_good.write_bytes(_make_fake_boot_img(good_toml))
        ok, cfg = ck.read_unixnu_toml_from_boot_img(p_good)
        assert ok, cfg
        assert ck.check_boot_img_darwinboot_timeout(p_good, cfg)[0]
        assert ck.check_boot_img_forbidden_boot_args(p_good, cfg, max_args_bytes=729)[0]

        for bad_label, bad_toml in [
            ("amfi", good_toml.replace("elden-audio=0", "elden-audio=0 amfi_get_out_of_my_way")),
            ("basic_off_amfi", good_toml + '\n[[entry]]\nid = "basic-off"\nargs = "-v amfi_get_out_of_my_way=1"\n'),
            ("quoted_hash_amfi", good_toml.replace("elden-audio=0", "elden-audio=0 #tag amfi_get_out_of_my_way=1")),
            ("multiline_amfi", '[boot]\ntimeout = 8\ndefault = "xnu"\n\n[[entry]]\nid = "xnu"\nargs = """-v elden-audio=0 efcc=0\namfi_get_out_of_my_way=1"""\n'),
            ("ufs_spin", good_toml.replace("elden-audio=0", "elden-audio=0 elden-ufs-adapt-spin=1")),
            ("bad_timeout", good_toml.replace("timeout = 8", "timeout = 0")),
            ("efcc1", good_toml.replace("efcc=0", "efcc=1")),
            ("over_729", good_toml.replace("elden-audio=0", "elden-audio=0 " + "x=1 " * 200)),
            ("other_over_729", good_toml + '\n[[entry]]\nid = "other"\nargs = "elden-audio=0 ' + "y=1 " * 200 + '"\n'),
            ("missing_gop_console", good_toml.replace("elden-gop-console ", "")),
            ("gop_console_zero", good_toml.replace("elden-gop-console", "elden-gop-console=0")),
            ("gop_console_override_zero", good_toml.replace("elden-gop-console", "elden-gop-console elden-gop-console=0")),
            ("efcc_hex1", good_toml.replace("efcc=0", "efcc=0x1")),
            ("efcc_2", good_toml.replace("efcc=0", "efcc=2")),
        ]:
            pb = pathlib.Path(td) / f"{bad_label}.img"
            pb.write_bytes(_make_fake_boot_img(bad_toml))
            ok_b, cfg_b = ck.read_unixnu_toml_from_boot_img(pb)
            if bad_label in ("quoted_hash_amfi", "multiline_amfi"):
                # Either parser rejects the malformed TOML (fail-closed) OR returns cfg caught by forbidden check.
                if not ok_b:
                    continue
            assert ok_b, f"{bad_label}: {cfg_b}"
            if bad_label == "bad_timeout":
                assert not ck.check_boot_img_darwinboot_timeout(pb, cfg_b)[0], bad_label
            else:
                assert not ck.check_boot_img_forbidden_boot_args(pb, cfg_b, max_args_bytes=729)[0], bad_label

        p_f2 = pathlib.Path(td) / "fat2.img"
        p_f2.write_bytes(_make_fake_boot_img(good_toml, corrupt_fat2=True))
        assert not ck.read_unixnu_toml_from_boot_img(p_f2)[0], "corrupt FAT2 must fail"

        # Explicitly verify minifh boot_a-only whitelist rejects boot_b and unlisted ranges.
        import minifh  # noqa: E402
        fake_img = pathlib.Path(td) / "dummy.img"
        fake_img.write_bytes(b"")
        try:
            minifh._admit(4, 321824, 24576, fake_img, data=b"\x00" * (24576 * 4096))
            raise AssertionError("minifh._admit allowed boot_b!")
        except minifh.AdmissionError as exc:
            assert "whitelist" in str(exc), exc
        try:
            minifh._admit(0, 0, 1, fake_img, data=b"\x00" * 4096)
            raise AssertionError("minifh._admit allowed LUN0 GPT sector!")
        except minifh.AdmissionError as exc:
            assert "whitelist" in str(exc), exc
    print("[PASS] test_ci_fat16_gate")


def test_gpt_boot_a_and_boot_b() -> None:
    real_dump = pathlib.Path(
        r"D:\Desktop\Git\Patch\Y700-Elden\edl_work\stage7-fullstack-h38-110g\live_logs\ci1\flash-log-1\lun4-main-before.bin"
    )
    if not real_dump.is_file():
        real_dump = pathlib.Path(
            "/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-h38-110g/live_logs/ci1/flash-log-1/lun4-main-before.bin"
        )
    raw = bytearray(real_dump.read_bytes())
    fvb.check_gpt(bytes(raw))

    # Mutate boot_b last LBA and recompute CRCs; check_gpt MUST reject.
    table, n, esize, _ = struct.unpack_from("<QIII", raw, 4096 + 72)
    for i in range(n):
        off = table * 4096 + i * esize
        if raw[off + 56:off + 128].decode("utf-16-le", errors="replace").split("\0", 1)[0] == "boot_b":
            struct.pack_into("<Q", raw, off + 40, 346400)
            break
    ent_crc = zlib.crc32(raw[table * 4096:table * 4096 + n * esize]) & 0xFFFFFFFF
    struct.pack_into("<I", raw, 4096 + 88, ent_crc)
    hdr = bytearray(raw[4096:8192])
    hdr_size = struct.unpack_from("<I", hdr, 12)[0]
    struct.pack_into("<I", hdr, 16, 0)
    hdr_crc = zlib.crc32(hdr[:hdr_size]) & 0xFFFFFFFF
    struct.pack_into("<I", raw, 4096 + 16, hdr_crc)
    try:
        fvb.check_gpt(bytes(raw))
        raise AssertionError("check_gpt accepted mutated boot_b!")
    except RuntimeError as exc:
        assert "boot_b" in str(exc), exc
    print("[PASS] test_gpt_boot_a_and_boot_b")


if __name__ == "__main__":
    test_ci_fat16_gate()
    test_gpt_boot_a_and_boot_b()
    print("ALL CI FAT16 + GPT TESTS PASSED")
