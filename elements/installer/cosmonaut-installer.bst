# Legacy two-root installer, for downstream consumers of installer/live-image-*.bst.
kind: manual
(@): include/cosmonaut-workspace.yml
config:
  build-commands:
  - just build-release
  install-commands:
  - just rootdir="%{install-root}" prefix="%{prefix}" install
  strip-commands:
  - '%{strip-binaries}'
