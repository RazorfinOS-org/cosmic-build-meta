# usbmuxd - talks to iPhones and iPads over USB; started by its udev rule.
kind: autotools

sources:
- kind: git_repo
  url: github:libimobiledevice/usbmuxd.git
  # The last tag, 1.1.1, does not build against current libplist.
  track: master
  ref: 1.1.1-89-g78a75a31a6c016782a7aeb82cc14b331a7adbc83

build-depends:
- freedesktop-sdk.bst:components/git.bst
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst

depends:
- freedesktop-sdk.bst:components/libimobiledevice.bst
- freedesktop-sdk.bst:components/libimobiledevice-glue.bst
- freedesktop-sdk.bst:components/libplist.bst
- freedesktop-sdk.bst:components/libusb.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  conf-local: >-
    --localstatedir=/var
    --with-udevrulesdir=%{prefix}/lib/udev/rules.d
    --with-systemdsystemunitdir=%{prefix}/lib/systemd/system

config:
  install-commands:
    (>):
    - |
      install -d "%{install-root}%{prefix}/lib/sysusers.d" "%{install-root}%{prefix}/lib/tmpfiles.d"
      echo 'u usbmux - "Apple USB multiplexing daemon" /var/lib/lockdown' \
        > "%{install-root}%{prefix}/lib/sysusers.d/usbmuxd.conf"
      # Pairing records.
      echo 'd /var/lib/lockdown 0700 usbmux usbmux -' \
        > "%{install-root}%{prefix}/lib/tmpfiles.d/usbmuxd.conf"
