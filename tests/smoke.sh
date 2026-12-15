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
