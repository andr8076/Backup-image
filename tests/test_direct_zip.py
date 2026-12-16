"""Test direct ZIP64 construction, standard extraction, metadata and corruption."""
import hashlib
import importlib.util
import os
import pathlib
import tempfile
import zipfile
import zlib

repo = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("direct_zip", repo / "backends/direct_zip.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

with tempfile.TemporaryDirectory() as td:
    d = pathlib.Path(td)
    work = d / "work"
    work.mkdir(mode=0o700)
    image = work / "archive"
    name = "fixture-\u00e6.img"
    member = name + ".zst"
    payload = bytes(range(256)) * 4096
    with image.open("w+b") as f:
        f.write(m.header(member))
        f.write(payload[:12345])
        # Model interruption after a durable frame and discard trailing bytes.
        f.write(b"unfinished")
        f.truncate(len(m.header(member)) + 12345)
        f.seek(0, 2)
        f.write(payload[12345:])
        m.seal_image(f, member, len(payload), zlib.crc32(payload))
    with zipfile.ZipFile(image) as z:
        assert z.namelist() == [member]
        assert z.getinfo(member).compress_type == zipfile.ZIP_STORED
        assert z.read(member) == payload
    initial = image.stat().st_ino
    (work / "checksum").write_text(hashlib.sha256(payload).hexdigest() + "  " + member + "\n")
    (work / "restore").write_text("Recovery instructions\n")
    m.prepare(work, d, name, False)
    assert image.stat().st_ino == initial
    with zipfile.ZipFile(image) as z:
        assert z.testzip() is None
        assert z.read(member) == payload
        assert z.read(member + ".sha256") == (work / "checksum").read_bytes()
        assert z.read(member + ".restore.txt") == b"Recovery instructions\n"
    # Prove the payload was not moved, and CRC detects actual corruption.
    with image.open("r+b") as f:
        f.seek(len(m.header(member)) + 17)
        f.write(b"\xff")
    with zipfile.ZipFile(image) as z:
        assert z.testzip() == member
    with image.open("r+b") as f:
        f.seek(len(m.header(member)) + 17)
        f.write(payload[17:18])
    with zipfile.ZipFile(image) as z:
        assert z.testzip() is None
    if os.geteuid() != 0:
        package = d / "fixture.backup.zip"
        m.publish(work, package, d, False)
        assert package.stat().st_ino == initial
        with zipfile.ZipFile(package) as z:
            assert z.read(member) == payload
        try:
            m.publish(work, package, d, False)
        except FileExistsError:
            pass
        else:
            raise AssertionError("Existing output was overwritten")
print("Direct ZIP64 header, checkpoint truncation, metadata, corruption and no-copy publication: passed")


# Exercise the exact production verifier on real concatenated Zstandard frames,
# independently of the compressor's physical-image reading path.
import re
import subprocess
import sys
script = (repo / "system-backup").read_text()
verify = re.search(r"<<'PYVERIFY'\n(.*?)^PYVERIFY$", script, re.M | re.S).group(1)
with tempfile.TemporaryDirectory() as td:
    d = pathlib.Path(td)
    w = d / "work"
    w.mkdir(mode=0o700)
    path = w / "archive"
    name = "system.img"
    member = name + ".zst"
    parts = [os.urandom(2*1024**2), b"repeat"*200000]
    raw = b"".join(parts)
    frames = [subprocess.check_output(["zstd", "-3", "--check", "-c"], input=p) for p in parts]
    payload = b"".join(frames)
    compressed = hashlib.sha256(payload).hexdigest()
    with path.open("w+b") as f:
        f.write(m.header(member))
        f.write(frames[0])
        f.write(frames[1])
        m.seal_image(f, member, len(payload), zlib.crc32(payload))
    (w / "checksum").write_text(compressed + "  " + member + "\n")
    (w / "restore").write_text("Recovery instructions\n")
    (d / "COMPLETE").write_text("complete\n")
    (d / "settings.json").write_text("{}\n")
    m.prepare(w, d, name, True)
    def verify_raw(expected):
        return subprocess.run([sys.executable, "-I", "-c", verify, str(path),
                               "sha256", "sha256", expected, str(len(raw)), "1", member],
                              capture_output=True, text=True, timeout=30)
    good = verify_raw(hashlib.sha256(raw).hexdigest())
    assert good.returncode == 0, good.stderr
    assert good.stdout.strip() == compressed
    assert verify_raw("0"*64).returncode != 0
    with zipfile.ZipFile(path) as z:
        assert {"COMPLETE", "PACKAGED", "settings.json"} <= set(z.namelist())
    if subprocess.run(["sh", "-c", "command -v unzip"], capture_output=True).returncode == 0:
        subprocess.run(["unzip", "-t", str(path)], check=True)
    with path.open("r+b") as f:
        f.seek(len(m.header(member)) + 15)
        b = f.read(1); f.seek(-1, 1); f.write(bytes([b[0] ^ 1]))
    assert verify_raw(hashlib.sha256(raw).hexdigest()).returncode != 0
print("Production verifier: real Zstandard frames, system metadata, bad digest and corrupt payload rejected")
