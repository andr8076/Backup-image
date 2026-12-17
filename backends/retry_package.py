"""Recognize an interrupted legacy consolidation using trusted attempt receipts."""
import hashlib
import pathlib
import re
import stat
import zipfile


def present(path):
    return path.exists() or path.is_symlink()


def trusted_file(path, uid=0):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_mode & 0o022:
        raise ValueError(f"Untrusted retry file: {path}")
    return st


def image_name(attempt, uid=0):
    names = set()
    for label in ("SHA256SUMS", "BLAKE3SUMS"):
        p = attempt / label
        if not present(p):
            continue
        trusted_file(p, uid)
        if p.stat().st_size > 65536:
            raise ValueError("Unexpected raw checksum receipt size")
        for line in p.read_text().splitlines():
            match = re.fullmatch(r"[a-fA-F0-9]{64} [ *]([^/\\\r\n]+\.img)", line)
            if match:
                names.add(match.group(1))
    if len(names) != 1:
        raise ValueError("Cannot identify a unique raw image from the saved checksums.")
    return names.pop()


def pending_package(attempt, destination, uid=0):
    """Return exact legacy archive path; never search by an unrelated filename."""
    marker = attempt / "PACKAGED"
    if not present(marker):
        return None
    trusted_file(marker, uid)
    name = image_name(attempt, uid)
    archive = destination / (name + ".zst")
    bundle = destination / (name.removesuffix(".img") + ".backup.zip")
    if not present(archive):
        if present(bundle):
            # The output may be owned by the invoking user. Do not edit or
            # certify it here; an existing final path is not a retry input.
            raise ValueError(f"A final ZIP already exists at {bundle}. Inspect or verify it; nothing overwritten.")
        raise ValueError("Packaging marker exists but the associated compressed image is unavailable.")
    trusted_file(archive, uid)
    if not archive.stat().st_size:
        raise ValueError("Saved compressed image is empty.")
    trusted_file(attempt / "COMPLETE", uid)
    trusted_file(attempt / "settings.json", uid)
    trusted_file(archive.with_name(archive.name + ".restore.txt"), uid)
    found = False
    for alg in ("blake3", "sha256"):
        receipt = archive.with_name(archive.name + "." + alg)
        if not present(receipt):
            continue
        trusted_file(receipt, uid)
        if receipt.stat().st_size > 65536 or not re.fullmatch(
                r"[a-f0-9]{64}  " + re.escape(archive.name) + r"\n?", receipt.read_text()):
            raise ValueError(f"Invalid compressed checksum receipt: {receipt}")
        found = True
    if not found:
        raise ValueError("Saved compressed image has no trusted checksum receipt.")
    return archive


def workspace_for(attempt, archive, uid=0):
    """Recognize only a workspace containing a hard link to this exact archive."""
    raw = attempt / archive.name.removesuffix(".zst")
    key = hashlib.sha256(str(raw).encode()).hexdigest()[:24]
    work = archive.parent / (".system-backup-pack-" + key)
    if not present(work):
        return None
    st = work.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
        return None
    payload = work / "archive"
    try:
        a = trusted_file(archive, uid)
        b = trusted_file(payload, uid)
    except (OSError, ValueError):
        return None
    if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino):
        return None
    return work


def release_workspace_payload(work, expected, uid=0):
    """Remove only the previously matched redundant payload, from a pinned directory."""
    import os
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if st.st_uid != uid or stat.S_IMODE(st.st_mode) != 0o700:
            raise ValueError("Untrusted old workspace")
        payload = os.stat("archive", dir_fd=fd, follow_symlinks=False)
        identity = f"{st.st_dev}:{st.st_ino}:{payload.st_dev}:{payload.st_ino}"
        if identity != expected or not stat.S_ISREG(payload.st_mode) or payload.st_uid != uid or payload.st_mode & 0o022:
            raise ValueError("Old workspace payload identity changed")
        os.unlink("archive", dir_fd=fd)
        os.fsync(fd)
    finally:
        os.close(fd)
