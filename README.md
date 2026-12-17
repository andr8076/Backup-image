# System Backup (Backup-image)

Development version 1.8.5. Linux selective recovery imaging and verified packaging of existing raw disk images.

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
| `./system-backup --retry` | Resume Btrfs recovery or compression |
| `./system-backup --retry --destination DIRECTORY` | Resume Ext4 compression or final packaging from its original destination |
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

New Btrfs live imaging runs default to `~/System-Backups`, with unique timestamped image names. Ext4 live imaging requires a separate physical destination drive and proposes a directory on the largest writable eligible drive. The dedicated backup directory and the existing staging directory are excluded from future live images. The final verified ZIP64 package belongs to the invoking user (0600), even when imaging uses sudo. Root-owned staging and incomplete checkpoints remain protected for safe retries; retained raw recovery images are handed over after successful packaging. Choose a destination that supports Linux ownership and permissions.

The output remains a standard ZIP64 containing Zstandard data and checksum/recovery files. New compression jobs write checkpointed Zstandard frames directly into the stored ZIP64 member, finalize its header and directory in place, append recovery metadata, and independently verify the final member's CRC, compressed SHA-256 and decompressed raw digest before publishing the same inode. No duplicate compressed-image copy is needed. Older schema-1 compression checkpoints continue to use the legacy packaging path. The current conservative live-imaging space estimate is unchanged. It is not encrypted. Keep a second copy on another physical disk and test an actual restore before relying on it.

## Live imaging profiles

- Btrfs: existing Arch-style GPT/EFI/systemd-boot profile, with snapshot-based selective cloning.
- Ext4: direct GPT disk with two partitions, Ext4 root and FAT EFI mounted at /efi, /boot/efi or /boot. Requires systemd-boot Type 1 entries, no active swap, no LVM/RAID/encryption, and a separate writable Linux filesystem on a different physical disk. The plan explicitly lists additional mounted drives that are excluded. It performs two live rsync passes, creates a new Ext4 filesystem inside a sparse image, updates the clone's root UUID references and verifies the cloned partition table and filesystems before packaging. The original source partitions are never formatted. EFI is copied and checked before the expensive root copy; the known mounted-volume dirty flag may be cleared on the clone only, and the original EFI bytes must remain unchanged during copying.
- Ext4 live copying is **not atomic or application-consistent**. Close applications, databases, VMs and avoid system updates; use an offline imaging method if a quiescent copy is required. Only completed raw images can be resumed for compression. Interrupted live imaging starts over. Ext4 keeps OneDrive and games on the source system filesystem; caches and previous backups are excluded.
- Other profiles are rejected, not silently imaged incorrectly. Existing raw image packaging is not tied to these layouts.

Example for an Ext4 machine (choose an actual existing mount):
```bash
./system-backup --plan --details
./system-backup --backup --destination /mnt/SSD/System-Backups
```
The estimate reserves working space for raw image, compressed stream and final ZIP. The final package is intended to be user-owned; root-owned staging is under .system-backup-ext4 in the chosen destination. Other drive fstab entries are preserved and may need editing if those drives are absent during recovery.

## Development status

This branch is a development candidate, not a released or hardware-qualified backup tool. AMD/Intel OpenCL execution, privileged Ext4 imaging and real recovery boots must be tested before production use. Use v1.7.0 on main for the existing workflow while this branch is reviewed.

Run `bash tests/smoke.sh` as a normal user for non-destructive syntax and diagnostics checks.

Interrupted legacy ZIP consolidation can be retried from its saved attempt and original archive destination without imaging or recompression. A legacy PACKAGED marker alone is not proof of ZIP completion. The one-time legacy ZIP conversion still copies the stored compressed stream; new jobs use the direct ZIP writer.
