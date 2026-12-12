# A separate libcosmic binary using the pinned workspace's dependency set.
# The engine here is the ISO-only system service, not the workspace daemon.
kind: manual
(@): include/cosmonaut-workspace.yml
sources:
  (>):
    - kind: patch
      path: patches/installer/wayland-app-id.patch
    - kind: local
      path: files/cosmic-installer
      directory: crates/cosmonaut-installer/src/bin
config:
  build-commands:
    - cargo build --frozen --release -p cosmonaut-installer --features libcosmic/a11y,libcosmic/dbus-config,libcosmic/multi-window --bin cosmic-install
  install-commands:
    - install -Dm755 target/release/cosmic-install "%{install-root}%{libexecdir}/cosmic-install"
