# udev rules for hardware systemd and the kernel do not cover.
kind: manual

sources:
- kind: local
  path: files/oci/hardware

build-depends:
- core-deps/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - install -Dm644 60-cosmic-hardware.rules "%{install-root}/usr/lib/udev/rules.d/60-cosmic-hardware.rules"
  - install -Dm755 cosmic-hid-is-via "%{install-root}/usr/lib/udev/cosmic-hid-is-via"
