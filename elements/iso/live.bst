# The live ISO: boots the image's own kernel into a live session whose root
# is a btrfs seed laid out like a bootc composefs install, and installs by
# moving that running filesystem onto the target disk. See
# files/live-iso/build.py.
#
# Built from the local OCI artifact. For release ISOs use the verified
# registry manifest via scripts/live_iso.py to keep its exact digest.
kind: script

build-depends:
  - iso/tools.bst
  - filename: oci/cosmic/image.bst
    config:
      location: /image

config:
  commands:
    - |
      mkdir -p /build /var/tmp
      WORK=/build python3 "%{libexecdir}/cosmic-live-iso/build.py" /image "%{install-root}"
