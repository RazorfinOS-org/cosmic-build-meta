# libgphoto2 - camera access; gvfs is the consumer. freedesktop-sdk-extra's
# build has no libusb, so it cannot see USB cameras.
kind: autotools

sources:
- kind: git_repo
  url: github:gphoto/libgphoto2.git
  track: 'v*.*.*'
  ref: v2.5.34-0-ga4ec9cc8b799d3e620c89feeaeb3ec86f362a12f

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst

depends:
- freedesktop-sdk.bst:components/libexif.bst
- freedesktop-sdk.bst:components/jpeg.bst
# Camera drivers load through libltdl.
- freedesktop-sdk.bst:components/libtool.bst
- freedesktop-sdk.bst:components/libusb.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  conf-local: >-
    --disable-static

config:
  install-commands:
    (>):
    # configure only warns when USB support is missing.
    - ls "%{install-root}%{libdir}"/libgphoto2_port/*/usb1.so
