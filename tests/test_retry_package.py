"""Nonprivileged regression tests for legacy package recovery."""
import hashlib
import importlib.util
import os
import pathlib
import tempfile

repo = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("retry_package", repo/"backends/retry_package.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
uid = os.geteuid()
with tempfile.TemporaryDirectory() as td:
    dest = pathlib.Path(td)
    attempt = dest/".system-backup-ext4"/"20261216-121227.uorfI0qe"
    attempt.mkdir(parents=True)
    name = "fixture.img"
    archive = dest/(name+".zst")
    (attempt/"COMPLETE").write_text("complete\n")
    (attempt/"PACKAGED").write_text("compression complete\n")
    (attempt/"settings.json").write_text("{}\n")
    (attempt/"SHA256SUMS").write_text("a"*64+"  "+name+"\n")
    archive.write_bytes(b"verified compressed data")
    receipt = dest/(archive.name+".sha256")
    receipt.write_text(hashlib.sha256(archive.read_bytes()).hexdigest()+"  "+archive.name+"\n")
    (dest/(archive.name+".restore.txt")).write_text("restore\n")
    (dest/"unrelated.img.zst").write_bytes(b"other archive")
    assert m.pending_package(attempt,dest,uid)==archive
    work = dest/(".system-backup-pack-"+hashlib.sha256(str(attempt/name).encode()).hexdigest()[:24])
    work.mkdir(mode=0o700)
    os.link(archive,work/"archive")
    assert m.workspace_for(attempt,archive,uid)==work
    st=work.stat(); payload=(work/"archive").stat()
    identity=f"{st.st_dev}:{st.st_ino}:{payload.st_dev}:{payload.st_ino}"
    try: m.release_workspace_payload(work,"wrong",uid)
    except ValueError: pass
    else: raise AssertionError("Unexpected cleanup of changed identity")
    assert (work/"archive").exists()
    m.release_workspace_payload(work,identity,uid)
    assert archive.exists() and not (work/"archive").exists()
    (work/"archive").write_bytes(b"other")
    assert m.workspace_for(attempt,archive,uid) is None
    def reject(message):
        try: m.pending_package(attempt,dest,uid)
        except (OSError,ValueError) as e: assert message in str(e), str(e)
        else: raise AssertionError("Unexpectedly accepted damaged checkpoint")
    receipt.write_text("invalid\n")
    reject("Invalid compressed checksum")
    receipt.write_text("b"*64+"  "+archive.name+"\n")
    archive.unlink()
    reject("associated compressed image is unavailable")
    (dest/"fixture.backup.zip").write_bytes(b"existing output")
    reject("final ZIP already exists")
    (attempt/"PACKAGED").unlink()
    assert m.pending_package(attempt,dest,uid) is None
print("Retry packaging: external destination, exact archive match, workspace identity, invalid receipt and existing output: passed")
