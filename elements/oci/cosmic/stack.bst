# Top-level stack for the COSMIC bootc image: every runtime bit that
# must end up in the squashed /layer.
#
# Mirrors elements/oci/gnomeos/stack.bst from gnome-build-meta.
kind: stack

depends:
  # System + COSMIC binary aggregate
  - cosmic-deps/deps.bst

  # Branding + bootc/composefs config
  - oci/integration/os-release.bst
  - oci/integration/bootc-config.bst
  - oci/integration/cosmic-install-config.bst
  - oci/integration/cosmic-presets.bst
  - oci/integration/cosmic-greeter-config.bst
  - oci/integration/cosmic-debug-tools.bst
  - oci/integration/os-updates.bst
  - oci/integration/flatpak-config.bst
  - oci/integration/shell-defaults.bst
  - oci/integration/mime-defaults.bst
  - oci/integration/cosmic-tuning.bst
  - oci/integration/hardware-rules.bst
  - oci/integration/fprintd-pam.bst
  - oci/integration/swap.bst
  - oci/integration/extrafs.bst

  # Kernel firmware + initramfs (kernel itself comes via cosmic-deps/deps.bst)
  - oci/initramfs.bst

# Gaming host support + curated non-Steam launcher/tool Flatpak preinstalls,
# only in the gaming variant (`-o gaming true`). This is the Bazzite-inspired
# layer: native Steam, gamescope game mode, GameMode, Steam controller rules,
# SDL controller DB, Vulkan discovery glue, native compatibility libs, and
# first-boot Flathub installs for Lutris/Heroic/etc. The same option also
# swaps components/linux.bst for the OGC kernel via the junction override
# in elements/freedesktop-sdk.bst.
(?):
- gaming == true:
    depends:
      (>):
      - gaming/deps.bst

public:
  bst:
    integration-commands:
    # glibc stages an empty ld.so.conf over FDSDK's integration file. Set
    # the include after staging all variants, or dri_gbm.so cannot find
    # libgallium and cosmic-comp exits before bringing up any outputs.
    - |
      echo 'include /etc/ld.so.conf.d/*.conf' > /etc/ld.so.conf
      ldconfig
      ldconfig -p | grep 'libgallium-.* => .*/GL/default/lib/'
      rm -rf /var/cache/ldconfig

    # A stale cosmic-bg default silently produces a blank desktop.
    - |
      for entry in /usr/share/cosmic/com.system76.CosmicBackground*/v1/all; do
        image=$(sed -n 's/.*source: Path("\([^"]*\)").*/\1/p' "$entry")
        test -s "$image" || { echo "Missing wallpaper for $entry: $image" >&2; exit 1; }
      done

    # Layout mandated by bootc / ostree
    - mkdir -p /boot
    - mkdir -p /sysroot
    - mkdir -p /sysroot/ostree
    # Relative symlink, matches gnome-build-meta
    - ln -sf sysroot/ostree ostree

    - rm --verbose --recursive --force /root || true
    # Created by 10-bootc.conf tmpfiles at runtime, but also needed for
    # the OCI image to be usable as a plain container.
    - mkdir -p /var/home
    - mkdir -p /var/roothome
    - mkdir -p /var/opt
    - mkdir -p /var/mnt

    - ln -sf /var/home /home
    - ln -sf /var/roothome /root
    - ln -sf /var/opt /opt
    - ln -sf /var/mnt /mnt

    - touch /etc/machine-id
