# A separate libcosmic binary using the pinned workspace's dependency set.
# The engine here is the ISO-only system service, not the workspace daemon.
kind: manual
(@): include/cosmonaut-workspace.yml
sources:
  (>):
    - kind: local
      path: files/cosmic-installer
      directory: crates/cosmonaut-installer/src/bin
config:
  build-commands:
    - cargo build --frozen --release -p cosmonaut-installer --bin cosmic-install
  install-commands:
    - install -Dm755 target/release/cosmic-install "%{install-root}%{libexecdir}/cosmic-install"
