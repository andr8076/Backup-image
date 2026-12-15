"""Nonprivileged tests of cloned boot configuration using temporary fixtures."""
import pathlib
import re
import subprocess
import sys
import tempfile

repo = pathlib.Path(__file__).resolve().parents[1]
s = (repo / "profiles/ext4.sh").read_text()
scripts = dict(re.findall(r"<<'((?:PY)[A-Z0-9_]*)'\n(.*?)^\1$", s, re.M | re.S))
assert {"PYSETEXT", "PYBOOTEXT"} <= scripts.keys()
for name, code in scripts.items():
    compile(code, name, "exec")
old = "f06f0c41-74c1-48f6-b1e8-3087f59cb3ca"
new = "cc74c24e-9295-4904-a052-f26c9c42cc57"
part = "9a7b2c1d-7a61-4609-84d0-9087b15ab09a"
with tempfile.TemporaryDirectory() as td:
    root = pathlib.Path(td) / "root"
    esp = pathlib.Path(td) / "efi"
    (root / "etc/kernel").mkdir(parents=True)
    (esp / "loader/entries").mkdir(parents=True)
    (esp / "linux").mkdir()
    (esp / "linux/kernel").write_bytes(b"fixture")
    (esp / "linux/initrd").write_bytes(b"fixture")
    fstab = root / "etc/fstab"
    entry = esp / "loader/entries/linux.conf"
    kernel = root / "etc/kernel/cmdline"
    fstab_original = f"UUID={old} / ext4 defaults 0 1\nUUID=other /mnt/SSD ext4 defaults 0 2\n"
    entry_original = f"title Test\nlinux /linux/kernel\ninitrd /linux/initrd\noptions root=UUID={old} rw\n"
    def reset():
        fstab.write_text(fstab_original)
        entry.write_text(entry_original)
        kernel.write_text(f"root=UUID={old} rw\n")
    def run():
        return subprocess.run([sys.executable, "-I", "-c", scripts["PYBOOTEXT"], str(root), str(esp), old, new, part], capture_output=True, text=True)
    reset()
    assert run().returncode == 0
    assert f"UUID={new} / ext4" in fstab.read_text()
    assert "UUID=other /mnt/SSD" in fstab.read_text()
    assert f"root=UUID={new}" in entry.read_text()
    assert f"root=UUID={new}" in kernel.read_text()
    reset()
    entry.write_text(entry_original.replace(old, "unknown"))
    assert run().returncode != 0
    assert fstab.read_text() == fstab_original
    reset()
    (esp / "linux/kernel").unlink()
    assert run().returncode != 0
    assert fstab.read_text() == fstab_original
print("Ext4 boot-config tests: passed (UUID update, external mount preservation, unknown root and missing kernel rejected)")
