"""Write a standard ZIP64 stored member in-place around checkpointed Zstd frames.

Only the small ZIP header and central directory are written around the image.
The payload is never moved, recompressed, or duplicated.
"""
import os
import pathlib
import re
import stat
import struct
import sys
import time
import zipfile

ALLOWED = """BLAKE3SUMS SHA256SUMS COMPLETE RESTORE.txt build.log clone-identity.txt
clone-uuid.txt efi.sha256 excluded-subvolumes.txt explicit-packages.txt foreign-packages.txt
home-exclusions.txt image-phase image-subvolumes.txt packages.txt partition-table.sfdisk
settings.json snapshot-identities.txt source-disks.txt source-geometry.txt source-kernel-cmdline.txt
source-subvolumes.txt swap-size uefi-entries.txt verified-image.txt excluded-mounts.txt filesystem-check.txt""".split()


def member_name(name):
    if not name or name in (".", "..") or any(c in name for c in "/\\\x00\r\n"):
        raise ValueError("Invalid archive member name")
    return name.encode("utf-8")


def header(name, length=0, crc=0):
    n = member_name(name)
    extra = struct.pack("<HHQQ", 1, 16, length, length)
    return struct.pack("<4s5H3I2H", b"PK\x03\x04", 45, 0 if n.isascii() else 0x800, 0, 0, 33,
                       crc, 0xffffffff, 0xffffffff, len(n), len(extra)) + n + extra


def seal_image(f, name, length, crc):
    """Finalize the existing payload and write a minimal ZIP64 directory."""
    n = member_name(name)
    h = header(name, length, crc)
    offset = len(h) + length
    if f.seek(0, os.SEEK_END) != offset:
        raise ValueError("Unexpected checkpointed payload length")
    f.seek(0)
    f.write(h)
    f.seek(offset)
    extra = struct.pack("<HHQQ", 1, 16, length, length)
    central = struct.pack("<4s6H3I5H2I", b"PK\x01\x02", (3 << 8) | 45, 45,
                          0 if n.isascii() else 0x800, 0, 0, 33, crc, 0xffffffff, 0xffffffff,
                          len(n), len(extra), 0, 0, 0, 0o100600 << 16, 0) + n + extra
    f.write(central)
    end = offset + len(central)
    f.write(struct.pack("<4sQ2H2I4Q", b"PK\x06\x06", 44, 45, 45, 0, 0, 1, 1,
                        len(central), offset))
    f.write(struct.pack("<4sIQI", b"PK\x06\x07", 0, end, 1))
    f.write(struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 0xffff, 0xffff,
                        0xffffffff, 0xffffffff, 0))
    f.flush()
    os.fsync(f.fileno())


def trusted(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise ValueError("Untrusted package input: " + str(path))
    return st


def syncdir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def prepare(work, directory, name, system):
    """Append metadata without copying the large stored image member."""
    path = work / "archive"
    trusted(path)
    archive = name + ".zst"
    receipt = work / "checksum"
    restore = work / "restore"
    trusted(receipt)
    trusted(restore)
    expected = receipt.read_bytes()
    if not re.fullmatch(rb"[0-9a-f]{64}  " + re.escape(archive.encode()) + rb"\n", expected):
        raise ValueError("Invalid compressed SHA-256 receipt")
    metadata = {archive + ".sha256": receipt, archive + ".restore.txt": restore}
    if system:
        st = directory.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
            raise ValueError("Untrusted recovery directory")
        for n in ALLOWED:
            p = directory / n
            if p.exists() or p.is_symlink():
                trusted(p)
                metadata[n] = p
        if not {"COMPLETE", "settings.json"} <= metadata.keys():
            raise ValueError("Missing recovery metadata")
    readme = ("Self-contained system backup: " + archive + "\n\n"
              "Extract into a private directory with enough free space. It is not encrypted.\n"
              "Read " + archive + ".restore.txt; check the compressed and restored raw image "
              "digests before restoration.\n").encode()
    literals = {"READ-ME-FIRST.txt": readme}
    if system:
        literals["PACKAGED"] = (time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n").encode()
    with zipfile.ZipFile(path, "a", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=3, allowZip64=True) as z:
        if z.namelist() != [archive]:
            raise ValueError("Unexpected initial ZIP directory")
        image_info = z.getinfo(archive)
        if image_info.compress_type != zipfile.ZIP_STORED or image_info.header_offset != 0:
            raise ValueError("Invalid stored Zstandard member")
        for n, p in sorted(metadata.items()):
            z.write(p, n)
        for n, data in literals.items():
            z.writestr(n, data)
    with path.open("rb") as f:
        os.fsync(f.fileno())
    # Check every small member. The image is checked independently by streaming
    # the FINAL package through both the decompressor and compressed SHA-256.
    with zipfile.ZipFile(path) as z:
        if set(z.namelist()) != {archive, *metadata, *literals} or len(z.namelist()) != 1+len(metadata)+len(literals):
            raise ValueError("Unexpected ZIP members")
        for n, p in metadata.items():
            with p.open("rb") as original, z.open(n) as member:
                while data := original.read(1024*1024):
                    if member.read(len(data)) != data:
                        raise ValueError("Metadata differs: " + n)
                if member.read(1):
                    raise ValueError("Metadata length differs: " + n)
        for n, data in literals.items():
            if z.read(n) != data:
                raise ValueError("Metadata differs: " + n)


def identity(st):
    return ':'.join(str(x) for x in (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))


def publish(work, package, directory, system, expected=None):
    """Publish without copying and hand over only the verified file."""
    path = work / "archive"
    st = trusted(path)
    user = None
    if os.geteuid() == 0:
        import pwd
        uid = os.environ.get("SUDO_UID", "")
        if not uid.isdecimal() or int(uid) <= 0:
            raise ValueError("Cannot identify the invoking user")
        user = pwd.getpwuid(int(uid))
    if system and (directory / "PACKAGED").exists():
        raise ValueError("Backup is already marked packaged")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        pin = os.fstat(fd)
        if identity(pin) != identity(st) or (expected is not None and identity(pin) != expected):
            raise ValueError("Package identity changed")
        os.fsync(fd)
        os.link(path, package, follow_symlinks=False)
        syncdir(package.parent)
        pub = package.lstat()
        if (pub.st_dev, pub.st_ino, pub.st_size) != (pin.st_dev, pin.st_ino, pin.st_size):
            raise ValueError("Published ZIP identity differs")
        os.fchmod(fd, 0o600)
        if user is not None:
            os.fchown(fd, user.pw_uid, user.pw_gid)
        os.fsync(fd)
        syncdir(package.parent)
        if system:
            marker = directory / "PACKAGED"
            with marker.open("x") as f:
                f.write(time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n")
                f.flush()
                os.fsync(f.fileno())
            syncdir(directory)
    finally:
        os.close(fd)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prepare":
        prepare(pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4], sys.argv[5] == "system")
    elif cmd == "publish":
        publish(pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4]), sys.argv[5] == "system", sys.argv[6])
    elif cmd == "identity":
        print(identity(trusted(pathlib.Path(sys.argv[2]))))
    else:
        raise SystemExit("Unknown direct ZIP command")
