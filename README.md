# System Backup (Backup-image)

Development version 1.8.0. Linux selective recovery imaging and verified packaging of existing raw disk images.

## Getting started

```bash
git clone --branch v1.8-universal https://github.com/andr8076/Backup-image.git
cd Backup-image
./system-backup
```

On an interactive terminal the script opens a menu. Run it as your normal user; administrator privileges are requested only for operations that need them.

| Command | Purpose |
| --- | --- |
| `./system-backup --doctor` | Read-only hardware and dependency diagnostics, without compute-driver probing |
| `./system-backup --plan --details` | Preview the supported live imaging profile and exclusions |
| `./system-backup --backup` | Start recovery imaging directly |
| `./system-backup --keep -- /path/to/disk.img` | Package an existing image, keeping the source |
| `./system-backup --retry` | Resume the saved recovery or compression attempt |
| `./system-backup --gpu list` | Probe GPU availability and stable PCI IDs |
| `./system-backup --gpu setup` | Install optional NVIDIA nvCOMP libraries |
| `./system-backup --gpu setup-opencl` | Install optional OpenCL Python libraries |
| `./system-backup --gpu none --backup` | CPU-only backup; no GPU probing |

## Hardware and dependencies

- Intel and AMD CPU compression use standard Zstandard. The existing benchmark measures actual sampled data and adjusts worker counts and compression levels.
- NVIDIA nvCOMP is optional. OpenCL is an **experimental** alternative for AMD, Intel, and NVIDIA GPUs, where compatible OpenCL runtimes and libzstd's sequence encoder are available. The adapter supplies GPU-generated match candidates to libzstd for entropy coding.
- The script prompts before installing missing required tools through pacman, apt, dnf or zypper. Optional Python packages live in separate user-owned virtual environments. GPU driver/runtime installation is not automatic. If a suitable runtime is missing, use the distribution's supported vendor runtime.
- GPUs are mapped conservatively to PCI devices. Ambiguous devices, unavailable runtimes, failed kernels, timeouts, failed CPU round-trips, and slower automatic candidates fall back to CPU. GPU libraries are not required to restore an archive.
- CPU-only mode bypasses GPU inventory and vendor-driver probing. GPU list/automatic mode may wake a discrete GPU.

## Output and safety

New live imaging runs default to `~/System-Backups`, with unique timestamped image names. The dedicated backup directory and the existing staging directory are excluded from future live images. The final verified ZIP64 package belongs to the invoking user (0600), even when imaging uses sudo. Root-owned staging and incomplete checkpoints remain protected for safe retries; retained raw recovery images are handed over after successful packaging. Choose a destination that supports Linux ownership and permissions.

The output remains a standard ZIP64 containing Zstandard data and checksum/recovery files. It is not encrypted. Keep a second copy on another physical disk and test an actual restore before relying on it.

**Live imaging is still limited to the supported Arch-style GPT/EFI/systemd-boot/Btrfs profile.** Other layouts are rejected, not silently imaged incorrectly. Existing raw image packaging is not tied to this layout.

## Development status

This branch is a development candidate, not a released or hardware-qualified backup tool. AMD/Intel OpenCL execution and real recovery boots must be tested before production use. Use v1.7.0 on main for the existing workflow while this branch is reviewed.

Run `bash tests/smoke.sh` as a normal user for non-destructive syntax and diagnostics checks.
