# The OS side of Steam's Gaming Mode: switching to and from COSMIC, and the
# system-update page. Switching without a password is off until an admin runs
# `sudo mkdir -p /etc/cosmic && sudo touch /etc/cosmic/session-switch-autologin`.
kind: manual

sources:
- kind: local
  path: files/gaming/session

build-depends:
- core-deps/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:components/polkit.bst
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:components/skopeo.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- gaming/gamescope-session-steam.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - install -Dm755 os-session-select "%{install-root}/usr/libexec/os-session-select"
  - install -Dm755 os-update "%{install-root}/usr/libexec/ogc/os-update"
  - install -Dm755 cosmic-session-switch "%{install-root}/usr/libexec/cosmic/cosmic-session-switch"
  - install -Dm644 -t "%{install-root}/usr/share/polkit-1/actions" io.github.razorfinos.session-switch.policy
  - install -Dm644 -t "%{install-root}/usr/share/applications" cosmic-gaming-mode.desktop
  - install -Dm644 60-gaming.conf "%{install-root}/usr/lib/sysctl.d/60-gaming.conf"
