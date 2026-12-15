#!/usr/bin/env bash
# Real fsck.fat fixture tests. No root privileges or actual disks are used.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."
source <(sed '/^# Load profile functions before the internal entry point/,$d' system-backup)
source profiles/ext4.sh
if ! command -v mkfs.fat >/dev/null || ! command -v fsck.fat >/dev/null; then
  echo 'Skipping EFI fixture test: mkfs.fat/fsck.fat unavailable.'
  exit 0
fi
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
img=$fixture/esp.img
truncate -s 128M "$img"
mkfs.fat -F 32 "$img" >/dev/null
ext4_check_fat "$img" "$fixture/check.log"
python3 - "$img" <<'PYDIRTY'
import sys
with open(sys.argv[1],"r+b") as f:
    f.seek(65); f.write(b"\x01")
PYDIRTY
if fsck.fat -n "$img" >/dev/null 2>&1; then
  echo 'Fixture unexpectedly clean' >&2
  exit 1
fi
ext4_check_fat "$img" "$fixture/check.log"
fsck.fat -n "$img" >/dev/null
python3 - "$img" <<'PYBAD'
import sys
with open(sys.argv[1],"r+b") as f:
    f.seek(65); f.write(b"\x03")
PYBAD
before=$(sha256sum "$img")
if (ext4_check_fat "$img" "$fixture/check.log") > "$fixture/failure.log" 2>&1; then
  echo 'Unexpectedly accepted unrelated EFI boot-sector difference' >&2
  exit 1
fi
[[ $(sha256sum "$img") == "$before" ]]
grep -q 'refusing automatic repair' "$fixture/failure.log"
echo 'EFI clean, dirty-flag repair and unrelated-error rejection: passed'
