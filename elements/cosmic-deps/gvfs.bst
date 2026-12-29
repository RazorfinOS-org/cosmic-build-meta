# gvfs - network shares, phones, cameras, trash and archives for cosmic-files
# and every GIO app. Online accounts, optical media and NFS are off.
kind: meson

sources:
- kind: tar
  url: gnome-downloads:gvfs/1.62/gvfs-1.62.0.tar.xz
  ref: dd8e6c255fd3bed5eeb190b59027c88b38e63c1be0932ddce9cfeb48f3c43d0f

build-depends:
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-meson.bst

depends:
- cosmic-deps/libmtp.bst
- cosmic-deps/udisks2.bst
- freedesktop-sdk-extra.bst:components/libgphoto2.bst
- freedesktop-sdk-extra.bst:components/samba.bst
- freedesktop-sdk.bst:components/avahi.bst
- freedesktop-sdk.bst:components/dbus.bst
- freedesktop-sdk.bst:components/fuse3.bst
- freedesktop-sdk.bst:components/glib.bst
- freedesktop-sdk.bst:components/gsettings-desktop-schemas.bst
- freedesktop-sdk.bst:components/libarchive.bst
- freedesktop-sdk.bst:components/libcap.bst
- freedesktop-sdk.bst:components/libgcrypt.bst
- freedesktop-sdk.bst:components/libgudev.bst
- freedesktop-sdk.bst:components/libimobiledevice.bst
- freedesktop-sdk.bst:components/libplist.bst
- freedesktop-sdk.bst:components/libsecret.bst
- freedesktop-sdk.bst:components/libsoup.bst
- freedesktop-sdk.bst:components/libusb.bst
- freedesktop-sdk.bst:components/libxml2.bst
- freedesktop-sdk.bst:components/openssh.bst
- freedesktop-sdk.bst:components/polkit.bst
- freedesktop-sdk.bst:components/systemd-libs.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

runtime-depends:
- cosmic-deps/libgphoto2-udev.bst
- cosmic-deps/usbmuxd.bst

variables:
  meson-local: >-
    -Darchive=true
    -Dbluray=false
    -Dcdda=false
    -Dgcr=false
    -Dgoa=false
    -Dnfs=false
    -Donedrive=false
    -Dwsdd=false
