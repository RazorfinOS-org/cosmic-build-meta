# Build a unified initramfs and stage it next to the kernel at
# /usr/lib/modules/$kver/initramfs.img -- exactly where bootc expects it.
# The kernel element itself ships vmlinuz there (fdsdk 26.08 layout).
#
# Mirrors elements/oci/initramfs.bst from gnome-build-meta. Uses the
# `generate-initramfs` script we ship in core-deps/generate-initramfs.bst.
# The kernel must be staged in the build sandbox so /lib/modules/$kver
# exists, hence the build-depend on components/linux.bst.
#
# x86_64: prepends concatenated AMD + Intel microcode so the result is
# a single combined initrd image.
kind: script

build-depends:
- oci/initramfs/deps.bst
- oci/initramfs/initial-scripts.bst
- core-deps/generate-initramfs.bst
- cosmic-deps/bootc.bst
- freedesktop-sdk.bst:components/linux.bst
- freedesktop-sdk.bst:components/fakecap.bst
- freedesktop-sdk.bst:vm/prepare-image.bst

variables:
  sysroot-seed: 3c60aadb-1985-4d3d-8834-be11dced0050

environment:
  LD_PRELOAD: /usr/libexec/fakecap/fakecap.so
  FAKECAP_DB: /fakecap
  ZSTDFLAGS: -T%{max-jobs}
  # Same set gnome-build-meta passes; our vendored copy-initramfs.py
  # also warns-instead-of-fails on any other unavailable optional
  # dlopen() feature, so this list does not need to be exhaustive.
  DLOPEN_NOTE_IGNORE: archive:fido2:qrencode:ip4tc
  INITRD_MODE: oci

environment-nocache:
- ZSTDFLAGS

config:
  commands:
  - mkdir -p /fakecap
  - |
    prepare-image.sh \
       --seed "%{sysroot-seed}" \
       --noroot --noboot >/dev/null

  - |
    version="$(ls -1 /lib/modules | head -n1)"
    # FDSDK uses a multiarch libdir (/usr/lib/$abi). We tell
    # generate-initramfs about both that and its /systemd subdir so
    # libsystemd-shared's dlopen() targets resolve.
    generate-initramfs /initramfs-root "${version}" /usr/lib/%{abi} /usr/lib/%{abi}/systemd /usr/lib /usr/lib/systemd
    # Both kernels must boot the live seed and the migrated encrypted disk.
    config="/usr/lib/modules/${version}/config"
    grep -qx 'CONFIG_FS_VERITY=y' "$config"
    for pair in BTRFS_FS:btrfs EROFS_FS:erofs DM_CRYPT:dm-crypt ZRAM:zram VIRTIO_BLK:virtio_blk BLK_DEV_LOOP:loop; do
      grep -qx "CONFIG_${pair%:*}=y" "$config" && continue
      find /initramfs-root/usr/lib/modules -name "${pair#*:}.ko*" -print -quit | grep -q . || {
        echo "Missing boot driver: ${pair}" >&2
        exit 1
      }
    done

  - |
    (
      cd /initramfs-root
      find . -print0 | sort -z | cpio --reproducible --null -H newc -o --quiet | zstd ${ZSTDFLAGS} >/initramfs.img
    )

  - |
    # FDSDK's linux-firmware ships AMD microcode but not the
    # pre-concatenated /usr/lib/firmware/intel-ucode/GenuineIntel.bin
    # (that's a Debian/Fedora-packaged artefact). Skip whichever
    # vendor blob isn't present rather than failing the build.
    case '%{arch}' in
      x86_64)
        mkdir -p /microcode/kernel/x86/microcode
        if compgen -G '/usr/lib/firmware/amd-ucode/microcode_amd*.bin' >/dev/null; then
          cat /usr/lib/firmware/amd-ucode/microcode_amd*.bin >/microcode/kernel/x86/microcode/AuthenticAMD.bin
        fi
        if [ -e /usr/lib/firmware/intel-ucode/GenuineIntel.bin ]; then
          cp /usr/lib/firmware/intel-ucode/GenuineIntel.bin /microcode/kernel/x86/microcode/GenuineIntel.bin
        fi
        if compgen -G '/microcode/kernel/x86/microcode/*.bin' >/dev/null; then
          (
            cd /microcode
            find . -print0 | sort -z | cpio --reproducible --null -H newc -o --quiet >/microcode.img
          )
        fi
      ;;
    esac

  - |
    version="$(ls -1 /lib/modules | head -n1)"
    mkdir -p "%{install-root}/usr/lib/modules/${version}"
    initrds=()
    case '%{arch}' in
      x86_64)
        # Only prepend the microcode bundle if we actually built one
        # (depends on whether AMD/Intel ucode is present in linux-firmware).
        if [ -e /microcode.img ]; then
          initrds+=(/microcode.img)
        fi
        ;;
    esac
    initrds+=(/initramfs.img)
    cat "${initrds[@]}" >"%{install-root}/usr/lib/modules/${version}/initramfs.img"

