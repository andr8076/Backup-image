#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash -n system-backup
bash -n profiles/ext4.sh
python3 -m py_compile backends/opencl_zstd.py
./system-backup --version
./system-backup --help >/dev/null
./system-backup --doctor
python3 - <<'PY'
import re,pathlib
s=pathlib.Path("system-backup").read_text()
for m in re.finditer(r"<<'((?:PY)[A-Z0-9_]*)'\n(.*?)^\1$",s,re.M|re.S):
    compile(m.group(2),m.group(1),"exec")
    print("Compiled",m.group(1))
PY

python3 tests/test_ext4.py

# Load exactly the shared functions available before the internal entry point.
# No root, imaging, mounting or package installation is performed.
(
  source <(sed '/^# Load profile functions before the internal entry point/,$d' system-backup)
  source profiles/ext4.sh
  declare -F avail human >/dev/null
  [[ $(avail .) =~ ^[0-9]+$ ]]
  reserve=1073741824
  [[ $(ext4_minimum) =~ ^[0-9]+$ ]]
  # Simulate both success and failure of the same privileged-path preflight.
  avail() { printf '900000000000\n'; }
  ext4_minimum() { printf '500000000000\n'; }
  ext4_check_staging_space /fixture
  avail() { printf '400000000000\n'; }
  if result=$( (ext4_check_staging_space /fixture) 2>&1); then exit 1; fi
  [[ $result == *'Insufficient staging space'* ]]
  avail() { return 1; }
  if result=$( (ext4_check_staging_space /fixture) 2>&1); then exit 1; fi
  [[ $result == *'Cannot determine available staging space'* ]]
  avail() { printf 'not-a-number\n'; }
  if result=$( (ext4_check_staging_space /fixture) 2>&1); then exit 1; fi
  [[ $result == *'Invalid staging-space measurements'* ]]
  printf 'Internal initialization and Ext4 space checks: passed\n'
)

bash tests/test_efi.sh

python3 tests/test_direct_zip.py

python3 tests/test_retry_package.py
