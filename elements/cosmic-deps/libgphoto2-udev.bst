# Camera access rules generated from libgphoto2's own device list. The "175"
# format is self-contained; newer ones need a rebuilt hwdb.
kind: manual

build-depends:
- core-deps/sandbox-tools.bst

depends:
- freedesktop-sdk-extra.bst:components/libgphoto2.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    rules="%{install-root}%{prefix}/lib/udev/rules.d/40-libgphoto2.rules"
    install -Dm644 /dev/null "$rules"
    "%{prefix}/lib/%{abi}/libgphoto2/print-camera-list" udev-rules version 175 > "$rules"
    case "$(cat "$rules")" in *ID_GPHOTO2*) ;; *) exit 1 ;; esac
