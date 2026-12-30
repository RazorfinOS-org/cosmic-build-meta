# Background OS updates. bootc's own timer requires /run/ostree-booted, which
# composefs boots never create, and its service reboots as soon as it is done.
kind: manual

sources:
- kind: local
  path: files/oci/updates
  directory: updates

build-depends:
- core-deps/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- cosmic-deps/bootc.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - install -Dm755 updates/network-unmetered "%{install-root}/usr/libexec/cosmic/network-unmetered"
  - install -Dm644 -t "%{install-root}/usr/lib/systemd/system" updates/cosmic-os-update.service updates/cosmic-os-update.timer
