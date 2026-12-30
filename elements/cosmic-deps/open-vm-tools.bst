# VMware guest tools: power operations, guest info, time sync, display resize
# and shared folders. No X11 agent, so no clipboard or drag-and-drop.
kind: autotools

sources:
- kind: tar
  url: github-releases:vmware/open-vm-tools/releases/download/stable-13.1.10/open-vm-tools-13.1.10-25901045.tar.gz
  ref: cfde6c8105fd533ed464480d3f7a53016989ae74aa5ee45ed36d626bd5b26e35
- kind: patch
  path: patches/open-vm-tools/gcc16.patch

build-depends:
- freedesktop-sdk-extra.bst:components/rpcsvc-proto.bst
# glib-genmarshal is a Python script.
- freedesktop-sdk.bst:components/python3.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst

depends:
- freedesktop-sdk.bst:components/fuse3.bst
- freedesktop-sdk.bst:components/glib.bst
- freedesktop-sdk.bst:components/libdrm.bst
- freedesktop-sdk.bst:components/libtirpc.bst
- freedesktop-sdk.bst:components/linux-pam.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/systemd.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  # resolutionKMS includes <vmwgfx_drm.h> without its drm/ prefix.
  conf-local: >-
    CPPFLAGS="-I%{includedir}/drm"
    --disable-static
    --disable-containerinfo
    --disable-deploypkg
    --disable-docs
    --disable-servicediscovery
    --disable-tests
    --disable-vgauth
    --enable-resolutionkms
    --enable-vmwgfxctrl
    --with-fuse=fuse3
    --with-tirpc
    --with-udev-rules-dir=%{prefix}/lib/udev/rules.d
    --without-dnet
    --without-icu
    --without-kernel-modules
    --without-x
    --without-xmlsec1

config:
  install-commands:
    (>):
    # Only serves drag-and-drop.
    - rm "%{install-root}%{bindir}/vmware-vmblock-fuse"
    - chmod a-x "%{install-root}%{prefix}/lib/udev/rules.d/99-vmware-scsi-udev.rules"
    - |
      # Upstream's file names PAM modules that no longer exist.
      cat > "%{install-root}%{sysconfdir}/pam.d/vmtoolsd" <<'EOF'
      #%PAM-1.0
      auth       substack     password-auth
      account    required     pam_nologin.so
      account    include      password-auth
      EOF
    - |
      install -d "%{install-root}%{prefix}/lib/systemd/system" "%{install-root}%{prefix}/lib/systemd/system-preset"
      cat > "%{install-root}%{prefix}/lib/systemd/system/vmtoolsd.service" <<'EOF'
      [Unit]
      Description=VMware guest tools
      ConditionVirtualization=vmware
      Before=display-manager.service

      [Service]
      ExecStart=/usr/bin/vmtoolsd
      TimeoutStopSec=5

      [Install]
      WantedBy=multi-user.target
      EOF
      echo 'enable vmtoolsd.service' > "%{install-root}%{prefix}/lib/systemd/system-preset/80-open-vm-tools.preset"
