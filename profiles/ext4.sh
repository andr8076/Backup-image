# Ext4 live selective clone profile. Direct GPT root + ESP with systemd-boot.
ext4_layout() {
  local p t src fs data n swap
  profile=ext4
  root=$(findmnt -n -o SOURCE -M /) || fail 'Cannot identify root partition.'
  [[ -b $root && $(lsblk -dnro TYPE "$root") == part ]] || fail 'Ext4 requires a direct root partition (no LVM, RAID or encryption).'
  esp=''; esp_mount=''
  for t in /efi /boot/efi /boot; do
    if [[ $(findmnt -n -o FSTYPE -M "$t" 2>/dev/null || :) == vfat ]]; then
      [[ -z $esp ]] || fail 'More than one EFI mount found.'
      esp=$(findmnt -n -o SOURCE -M "$t"); esp_mount=$t
    fi
  done
  [[ -b $esp && $(lsblk -dnro TYPE "$esp") == part ]] || fail 'Ext4 requires a mounted FAT EFI partition.'
  p=$(lsblk -dnro PKNAME "$root")
  [[ -n $p && $(lsblk -dnro PKNAME "$esp") == "$p" ]] || fail 'Root and ESP must share the source disk.'
  disk=/dev/$p
  [[ $(lsblk -dnro TYPE "$disk") == disk && $(lsblk -dnro PTTYPE "$disk") == gpt && $(lsblk -dnro LOG-SEC "$disk") == 512 ]] || fail 'Ext4 requires GPT with 512-byte logical sectors.'
  n=$(lsblk -nr -o TYPE "$disk" | grep -c '^part$')
  [[ $n == 2 ]] || fail 'Ext4 profile cannot omit extra source-disk partitions.'
  [[ $(lsblk -dnro PARTTYPE "$esp" | tr A-F a-f) == c12a7328-f81f-11d2-ba4b-00a0c93ec93b && -d /sys/firmware/efi ]] || fail 'UEFI system partition required.'
  swap=$(swapon --show=NAME --noheadings --raw) || fail 'Cannot determine active swap.'
  [[ -z $swap ]] || fail 'Active swap is not yet supported by the Ext4 profile.'
  owner=${SUDO_USER:-$(id -un)}
  [[ $owner != root ]] || fail 'Start as your normal user.'
  ownerhome=$(getent passwd "$owner" | cut -d: -f6); ownergroup=$(id -gn "$owner")
  [[ -d $ownerhome ]] || fail 'Cannot resolve invoking user home.'
  external_mounts=()
  data=$(findmnt -rn -o TARGET,SOURCE,FSTYPE) || fail 'Cannot enumerate filesystems.'
  while read -r t src fs; do
    [[ $t == / || $t == "$esp_mount" ]] && continue
    case $t in
      /run/media/*|/mnt/*|/media/*)
        [[ $t =~ ^/[A-Za-z0-9._/-]+$ ]] || fail "Unsupported mount path: $t"
        [[ $src != "$root" && $src != "$esp" && $src != "$root"\[* && $src != "$esp"\[* ]] || fail "Source partition mounted again at $t."
        external_mounts+=("$t");;
      /dev|/dev/*|/proc|/proc/*|/sys|/sys/*|/run|/run/*|/tmp|/tmp/*) continue;;
      *) fail "Additional filesystem at $t ($fs); this profile cannot safely omit it.";;
    esac
  done <<< "$data"
  base=''
}
ext4_used() {
  local bytes
  bytes=$(df -B1 --output=used / | awk 'NR==2 {print $1}') || return 1
  [[ $bytes =~ ^[0-9]+$ ]] || return 1
  printf '%s\n' "$bytes"
}
ext4_minimum() {
  local u
  u=$(ext4_used) || return 1
  printf '%s\n' "$((3*u+reserve+8*1024**3))"
}
ext4_check_staging_space() {
  local free needed
  free=$(avail "$1") || fail "Cannot determine available staging space at $1."
  needed=$(ext4_minimum) || fail 'Cannot determine required staging space.'
  [[ $free =~ ^[0-9]+$ && $needed =~ ^[0-9]+$ ]] || fail 'Invalid staging-space measurements.'
  (( free > needed )) || fail "Insufficient staging space at $1: $(human "$free") available; $(human "$needed") required."
}
ext4_destination() {
  local d=$1 dev fs parent
  [[ $d == /* && -d $d && ! -L $d && $(realpath -e -- "$d") == "$d" ]] || fail 'Choose a real destination directory on a separate mounted drive.'
  dev=$(findmnt -n -o SOURCE -T "$d"); fs=$(findmnt -n -o FSTYPE -T "$d")
  dev=${dev%%\[*}
  case $fs in ext4|btrfs|xfs) ;; *) fail "Unsupported destination filesystem: $fs.";; esac
  [[ -b $dev && $(lsblk -dnro TYPE "$dev") == part ]] || fail 'Destination must be on a direct partition on a separate disk.'
  parent=$(lsblk -dnro PKNAME "$dev")
  [[ -n $parent && /dev/$parent != "$disk" ]] || fail 'Ext4 live backup requires storage on a different physical disk.'
  base=$d/.system-backup-ext4
}
ext4_candidates() {
  local t dev fs parent free best_free=0
  ext4_default=''
  heading 'Separate destination drives'
  for t in "${external_mounts[@]}"; do
    [[ -d $t && -w $t ]] || continue
    fs=$(findmnt -n -o FSTYPE -M "$t"); dev=$(findmnt -n -o SOURCE -M "$t"); dev=${dev%%\[*}
    case $fs in ext4|btrfs|xfs) ;; *) continue;; esac
    [[ -b $dev && $(lsblk -dnro TYPE "$dev") == part ]] || continue
    parent=$(lsblk -dnro PKNAME "$dev")
    [[ -n $parent && /dev/$parent != "$disk" ]] || continue
    free=$(avail "$t") || continue
    row "$t" "$(human "$free") free ($fs)"
    if (( free > best_free )); then ext4_default=$t/System-Backups; best_free=$free; fi
  done
  [[ -n $ext4_default ]] || note 'No writable separate destination found.'
}
ext4_plan() {
  local t
  heading 'SYSTEM BACKUP'
  printf '  Selective live Ext4 recovery image | v%s\n' "$VERSION"
  hardware_summary
  row 'Source disk' "$disk ($(lsblk -dnro SIZE "$disk"))"
  row 'Root' "$root (Ext4)"
  row 'EFI' "$esp mounted at $esp_mount"
  row 'Used root space' "$(human "$(ext4_used)")"
  row 'Staging estimate' "$(human "$(ext4_minimum)") (raw + compressed + ZIP)"
  heading 'Backup scope'
  note 'Includes operating system, boot files, settings and personal data on the system disk.'
  note 'Excludes caches, previous backups, virtual filesystems and all other mounted drives.'
  for t in "${external_mounts[@]}"; do row 'Not included' "$t"; done
  note 'Ext4 has no native snapshot: a live copy is NOT atomic or application-consistent.'
  note 'Close applications, stop databases/VMs and avoid updates. Use offline imaging for a quiescent copy.'
  note 'OneDrive and game downloads on the root filesystem are included.'
  note 'Other drive fstab entries are preserved; adjust them if absent during recovery.'
  ext4_candidates
  if (( details )); then heading 'Source disk layout'; lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINTS "$disk"; fi
  power_summary
}
# Accept only the known mounted-source dirty-bit report, not arbitrary FAT errors.
# Production callers must first verify the target is the clone's unmounted loop.
ext4_check_fat() {
  local target=$1 log=$2 report rc=0
  report=$(LC_ALL=C fsck.fat -n "$target" 2>&1) || rc=$?
  printf '%s\n' "$report" >> "$log"
  (( rc != 0 )) || return 0
  if (( rc != 1 )) || ! python3 -I - "$target" "$report" <<'PYFATREPORT'
import re,sys
target,report=sys.argv[1:]
lines=[x.strip() for x in report.splitlines() if x.strip()]
expected_dirty=[
    "Dirty bit is set. Fs was not properly unmounted and some data may be corrupt.",
    "Automatically removing dirty bit.",
    "Leaving filesystem unchanged.",
]
if len(lines)<5 or not re.fullmatch(r"fsck\.fat [0-9.]+(?: \([^)]+\))?",lines[0]):
    raise SystemExit(1)
if not re.fullmatch(re.escape(target)+r": \d+ files?, \d+/\d+ clusters",lines[-1]):
    raise SystemExit(1)
middle=lines[1:-1]
# A mounted FAT32 volume can differ from its backup boot sector in byte 65;
# FAT12/16 uses byte 37. Only the single dirty bit is eligible for repair.
if middle[:2]==["There are differences between boot sector and its backup.",
               "This is mostly harmless. Differences: (offset:original/backup)"]:
    if len(middle)<4 or middle[2] not in ("65:01/00","37:01/00") or middle[3]!="Not automatically fixing this.":
        raise SystemExit(1)
    middle=middle[4:]
raise SystemExit(0 if middle==expected_dirty else 1)
PYFATREPORT
  then
    printf '%s\n' "$report" >&2
    fail 'EFI filesystem has unexpected errors; refusing automatic repair.'
  fi
  note 'The cloned EFI volume inherited the mounted source dirty flag; clearing it on the clone only.'
  rc=0
  LC_ALL=C fsck.fat -a "$target" >> "$log" 2>&1 || rc=$?
  (( rc == 0 || rc == 1 )) || fail 'Clone EFI dirty-flag repair failed.'
  LC_ALL=C fsck.fat -n "$target" >> "$log" 2>&1 || {
    cat "$log" >&2
    fail 'EFI filesystem still fails verification after clone-only repair.'
  }
}
ext4_build() (
  local omit=${1:?} saved_dest=${2:?} saved_keep=${3:?} saved_level=${4:?} saved_threads=${5:?} saved_reserve=${6:?}
  local resume_build=${9:-0} saved_gpu=${10:-auto}
  local out tmp dst boot rl='' bl='' image='' final='' t rc host bytes rstart rbytes estart ebytes old_uuid new_uuid partuuid efi_sha current_efi_sha
  [[ $omit == no ]] || fail 'Ext4 currently includes OneDrive data.'
  [[ $resume_build == 0 ]] || fail 'Ext4 cannot resume unfinished imaging. Start a new backup.'
  gpu_valid_policy "$saved_gpu" || fail 'Invalid saved GPU policy.'
  ext4_destination "$saved_dest"
  [[ -f $esp_mount/EFI/systemd/systemd-bootx64.efi && -d $esp_mount/loader/entries ]] || fail 'Ext4 profile requires systemd-boot Type 1 entries.'
  if compgen -G "$esp_mount/EFI/Linux/*.efi" >/dev/null; then fail 'UKI boot entries are not supported by this profile.'; fi
  reserve=$((10#$saved_reserve*1024*1024))
  ext4_check_staging_space "$saved_dest"
  [[ ! -L $base ]] || fail 'Unsafe staging directory.'
  if [[ ! -e $base ]]; then mkdir -m750 -- "$base"; chgrp "$ownergroup" "$base"; fi
  [[ -d $base && ! -L $base && $(stat -c %u "$base") == 0 && $(stat -c %a "$base") == 750 ]] || fail 'Staging must be root-owned with mode 750.'
  out=$(mktemp -d -- "$base/$(date +%Y%m%d-%H%M%S).XXXXXXXX")
  chgrp "$ownergroup" "$out"; chmod 750 "$out"
  tmp=$(mktemp -d /run/system-backup-ext4.XXXXXXXX); dst=$tmp/root; boot=$tmp/efi
  mkdir "$dst" "$boot"
  cleanup_ext4() {
    local rc=$? safe=1
    set +e
    if mountpoint -q "$boot"; then umount "$boot" || safe=0; fi
    if mountpoint -q "$dst"; then umount "$dst" || safe=0; fi
    if (( safe )); then
      [[ -z $bl ]] || losetup -d "$bl" || safe=0
      [[ -z $rl ]] || losetup -d "$rl" || safe=0
    fi
    if (( safe )); then
      rmdir "$dst" "$boot" "$tmp" 2>/dev/null
      if (( rc )) && [[ -n $image && $image == "$out/"*.partial ]]; then rm -f -- "$image"; fi
    fi
    if (( rc )); then
      chgrp "$ownergroup" "$out/build.log" 2>/dev/null; chmod 640 "$out/build.log" 2>/dev/null
      note "Ext4 imaging stopped. Inspect $out/build.log. Unfinished live copies are not resumable."
      (( safe )) || note "Temporary mount or loop device could not be detached: $tmp"
    fi
  }
  trap cleanup_ext4 EXIT; trap 'exit 130' INT; trap 'exit 143' TERM
  exec > >(tee -a "$out/build.log") 2>&1
  note "Root-protected staging: $out"
  python3 -I - "$out/settings.json" "$omit" "$saved_dest" "$saved_keep" "$saved_level" "$saved_threads" "$saved_reserve" "$saved_gpu" <<'PYSETEXT'
import json,subprocess,sys
from pathlib import Path
p,omit,dest,keep,level,threads,reserve,gpu=sys.argv[1:]
fs=subprocess.check_output(["findmnt","-rn","-T",dest,"-o","SOURCE,FSTYPE,UUID"],text=True).strip()
Path(p).write_text(json.dumps(dict(schema=1,profile="ext4",onedrive=omit,destination=dest,keep=int(keep),level=int(level),threads=int(threads),reserve_mib=int(reserve),gpu=gpu,destination_filesystem=fs),indent=2)+"\n")
PYSETEXT
  lsblk -b -o NAME,SIZE,START,FSTYPE,UUID,PARTUUID,MOUNTPOINTS "$disk" > "$out/source-disks.txt"
  sfdisk --dump "$disk" > "$out/partition-table.sfdisk"
  cp /proc/cmdline "$out/source-kernel-cmdline.txt"
  printf '%s\n' "${external_mounts[@]}" > "$out/excluded-mounts.txt"
  bytes=$(blockdev --getsize64 "$disk")
  rstart=$(lsblk -dnro START "$root"); rbytes=$(blockdev --getsize64 "$root")
  estart=$(lsblk -dnro START "$esp"); ebytes=$(blockdev --getsize64 "$esp")
  old_uuid=$(blkid -s UUID -o value "$root"); partuuid=$(blkid -s PARTUUID -o value "$root"); new_uuid=$(uuidgen)
  [[ $rstart =~ ^[0-9]+$ && $estart =~ ^[0-9]+$ && $bytes =~ ^[0-9]+$ && $rbytes =~ ^[0-9]+$ && $ebytes =~ ^[0-9]+$ && -n $old_uuid && -n $partuuid ]] || fail 'Invalid disk geometry.'
  host=$(tr -cd 'A-Za-z0-9._-' </etc/hostname)
  image=$out/${host:-linux}-ext4-recovery-$(basename "$out").img.partial
  (set -o noclobber; : > "$image")
  truncate -s "$bytes" "$image"
  sfdisk --no-reread --no-tell-kernel "$image" < "$out/partition-table.sfdisk"
  sfdisk --verify "$image"
  [[ -f $image && ! -L $image ]] || fail 'Image is not a regular file.'
  # Verify the EFI clone before starting the expensive root copy. Record the
  # original bytes so a boot update during copying cannot go unnoticed.
  stage 'Copying and prechecking EFI system partition'
  dd if="$esp" of="$image" bs=4M oflag=seek_bytes seek="$((estart*512))" conv=notrunc,fsync status=progress
  bl=$(losetup --find --show --offset "$((estart*512))" --sizelimit "$ebytes" "$image")
  [[ $bl == /dev/loop* && $(losetup -n -O BACK-FILE "$bl") == "$image" && $(blockdev --getsize64 "$bl") == "$ebytes" ]] || fail 'EFI loop mapping verification failed.'
  cmp "$esp" "$bl" || fail 'EFI partition changed while copying.'
  efi_sha=$(sha256sum -- "$bl"); efi_sha=${efi_sha%% *}
  [[ $efi_sha =~ ^[0-9a-f]{64}$ ]] || fail 'Cannot hash the original EFI bytes.'
  ext4_check_fat "$bl" "$out/filesystem-check.txt"
  rl=$(losetup --find --show --offset "$((rstart*512))" --sizelimit "$rbytes" "$image")
  [[ $rl == /dev/loop* && $(losetup -n -O BACK-FILE "$rl") == "$image" && $(blockdev --getsize64 "$rl") == "$rbytes" ]] || fail 'Loop mapping verification failed.'
  stage 'Preparing Ext4 filesystem inside the new image'
  mkfs.ext4 -F -U "$new_uuid" -E lazy_itable_init=0,lazy_journal_init=0 "$rl"
  mount -t ext4 -o nodev,nosuid,noexec "$rl" "$dst"
  [[ $(findmnt -n -o SOURCE -M "$dst") == "$rl" ]] || fail 'Clone root is not the expected loop device.'
  cat > "$out/home-exclusions.txt" <<'EXTFILTER'
/dev/***
/proc/***
/sys/***
/run/***
/tmp/***
/lost+found/***
/var/cache/pacman/pkg/***
/home/*/Linux-Recovery/***
/home/*/System-Backups/***
/home/*/.cache/***
/home/*/.local/share/Trash/***
EXTFILTER
  printf '%s/***\n' "$esp_mount" "${external_mounts[@]}" >> "$out/home-exclusions.txt"
  local -a copyargs=(-aHAXSx --numeric-ids --delete --info=progress2,stats2 --exclude-from="$out/home-exclusions.txt")
  stage 'Copying live Ext4 filesystem (first pass)'
  rc=0; rsync "${copyargs[@]}" / "$dst/" || rc=$?
  [[ $rc == 0 || $rc == 24 ]] || fail "First rsync pass failed ($rc)."
  stage 'Reconciling changes (second pass with checksums)'
  rsync "${copyargs[@]}" --checksum / "$dst/" || fail 'Second rsync pass failed. Close applications and retry.'
  for t in /dev /proc /sys /run /tmp "$esp_mount" "${external_mounts[@]}"; do
    [[ $t != /run/media/* ]] || continue
    [[ $(realpath -m -- "$dst$t") == "$dst$t" ]] || fail "Unexpected symlink in clone mountpoint $t."
    mkdir -m755 -p -- "$dst$t"
    chmod 755 -- "$dst$t"
  done
  chmod 1777 "$dst/tmp"
  stage 'Checking source EFI has not changed during root copy'
  current_efi_sha=$(sha256sum -- "$esp"); current_efi_sha=${current_efi_sha%% *}
  [[ $current_efi_sha == "$efi_sha" ]] || fail 'Source EFI changed during root copy. Avoid kernel and bootloader updates during imaging.'
  [[ $bl == /dev/loop* && $(losetup -n -O BACK-FILE "$bl") == "$image" && $(blockdev --getsize64 "$bl") == "$ebytes" ]] || fail 'EFI loop mapping verification failed.'
  mount -t vfat -o nodev,nosuid,noexec "$bl" "$boot"
  [[ $(findmnt -n -o SOURCE -M "$boot") == "$bl" && -f $boot/EFI/systemd/systemd-bootx64.efi && -d $boot/loader/entries ]] || fail 'Unsupported EFI bootloader.'
  python3 -I - "$dst" "$boot" "$old_uuid" "$new_uuid" "$partuuid" <<'PYBOOTEXT'
import pathlib,re,sys
root,esp=map(pathlib.Path,sys.argv[1:3])
old,new,part=sys.argv[3:]
def stop(m): raise SystemExit(m)
def checked(p):
    if p.is_symlink() or not p.is_file(): stop("Unexpected boot configuration: "+str(p))
    if root not in p.resolve().parents and esp not in p.resolve().parents: stop("Configuration outside clone")
    return p.read_text()
fstab=root/"etc/fstab"
text=checked(fstab)
entries=[line.split() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
roots=[x for x in entries if len(x)>=2 and x[1]=="/"]
if len(roots)!=1 or roots[0][0].lower() not in ("uuid="+old.lower(),"partuuid="+part.lower()):
    stop("Unsupported fstab root identifier")
def replace_uuid(text):
    return re.sub(re.escape(old),new,text,flags=re.I)
files=list((esp/"loader/entries").glob("*.conf"))
if not files: stop("No systemd-boot Type 1 entries")
if any((esp/"EFI/Linux").glob("*.efi")): stop("UKI boot entries are not supported")
changed=[]
for path in files:
    text=checked(path)
    options=[line for line in text.splitlines() if re.match(r"^\s*options\s",line)]
    tokens=[t.lower() for line in options for t in line.split() if t.startswith("root=")]
    if len(tokens)!=1 or tokens[0] not in ("root=uuid="+old.lower(),"root=partuuid="+part.lower()):
        stop("Unsupported root identifier in "+path.name)
    for line in text.splitlines():
        m=re.match(r"^\s*(linux|initrd)\s+(\S+)\s*$",line)
        if m:
            p=esp/m.group(2).lstrip("/")
            if not p.is_file() or esp.resolve() not in p.resolve().parents:
                stop("Missing/invalid boot file in "+path.name)
    if not any(re.match(r"^\s*linux\s",line) for line in text.splitlines()):
        stop("Non-Type-1 boot entry: "+path.name)
    changed.append((path,replace_uuid(text)))
fstab.write_text(replace_uuid(checked(fstab)))
for path,text in changed: path.write_text(text)
kernel=root/"etc/kernel/cmdline"
if kernel.exists(): kernel.write_text(replace_uuid(checked(kernel)))
PYBOOTEXT
  if [[ ! -f $boot/EFI/BOOT/BOOTX64.EFI ]]; then mkdir -p "$boot/EFI/BOOT"; cp "$boot/EFI/systemd/systemd-bootx64.efi" "$boot/EFI/BOOT/BOOTX64.EFI"; fi
  test -s "$dst/etc/passwd"; test -s "$dst/usr/lib/systemd/systemd"
  stage 'Checking new filesystems and partition table'
  sync -f "$dst"; sync -f "$boot"; umount "$boot"; umount "$dst"
  # Reconfirm that the repair/check target is our unmounted image partition.
  [[ $bl == /dev/loop* && $(losetup -n -O BACK-FILE "$bl") == "$image" && $(blockdev --getsize64 "$bl") == "$ebytes" ]] || fail 'EFI loop mapping verification failed.'
  ext4_check_fat "$bl" "$out/filesystem-check.txt"
  e2fsck -fn "$rl" >> "$out/filesystem-check.txt" 2>&1 || { cat "$out/filesystem-check.txt"; fail 'Ext4 filesystem check failed.'; }
  losetup -d "$bl"; bl=''; losetup -d "$rl"; rl=''
  sfdisk --verify "$image"
  final=${image%.partial}; mv -T -- "$image" "$final"; image=$final
  stage 'Hashing verified raw image'
  (cd "$out"; sha256sum -- "${final##*/}" > SHA256SUMS)
  cat > "$out/RESTORE.txt" <<RESTORE
Selective live Ext4 GPT recovery image of $disk ($bytes bytes).
EFI is mounted at $esp_mount in the restored OS.
Only the source system disk is included; see excluded-mounts.txt.
Other drive fstab entries are preserved; edit fstab if absent during recovery.
Root filesystem UUID changed to $new_uuid. Partition identifiers and EFI
identity are preserved. Do not attach a restored duplicate beside the original.
Live rsync copies are not point-in-time or application-consistent snapshots.
Checksums and filesystem checks do not prove consistency or bootability.
Use a UEFI live USB, verify archive and raw SHA256SUMS, and restore to a verified
unmounted disk of at least $bytes bytes. Restoration erases the entire target.
The archive is not encrypted. Firmware NVRAM and TPM state are not copied.
RESTORE
  sync -f "$out"
  date -Is > "$out/COMPLETE.new"; sync -f "$out/COMPLETE.new"; mv -T "$out/COMPLETE.new" "$out/COMPLETE"; sync -f "$out"
  printf 'COMPLETE: %s\n' "$final"
)
