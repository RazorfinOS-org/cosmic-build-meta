# qemu-ga only, from the SDK companion's QEMU source: clean shutdown, freeze
# and guest info under KVM hosts. Starts when the host offers its port.
kind: manual

(@): freedesktop-sdk-extra.bst:include/qemu-source.yml

build-depends:
- freedesktop-sdk.bst:components/perl.bst
- freedesktop-sdk.bst:components/python3-setuptools.bst
- freedesktop-sdk.bst:components/python3-wheel.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-meson.bst

depends:
- freedesktop-sdk.bst:components/glib.bst
- freedesktop-sdk.bst:components/systemd-libs.bst
- freedesktop-sdk.bst:components/zlib.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

config:
  configure-commands:
  - |
    ./configure \
      --prefix=%{prefix} \
      --sysconfdir=%{sysconfdir} \
      --localstatedir=/ \
      --without-default-features \
      --disable-system \
      --disable-user \
      --disable-tools \
      --disable-docs \
      --enable-guest-agent \
      --enable-libudev

  build-commands:
  - ninja -C build qga/qemu-ga

  install-commands:
  - install -Dm755 build/qga/qemu-ga "%{install-root}%{bindir}/qemu-ga"
  - |
    install -d "%{install-root}%{prefix}/lib/systemd/system" "%{install-root}%{prefix}/lib/udev/rules.d"
    cat > "%{install-root}%{prefix}/lib/systemd/system/qemu-guest-agent.service" <<'EOF'
    [Unit]
    Description=QEMU Guest Agent
    BindsTo=dev-virtio\x2dports-org.qemu.guest_agent.0.device
    After=dev-virtio\x2dports-org.qemu.guest_agent.0.device
    IgnoreOnIsolate=yes

    [Service]
    UMask=0077
    ExecStart=/usr/bin/qemu-ga --method=virtio-serial --path=/dev/virtio-ports/org.qemu.guest_agent.0
    Restart=always
    RestartSec=1
    EOF
    cat > "%{install-root}%{prefix}/lib/udev/rules.d/99-qemu-guest-agent.rules" <<'EOF'
    SUBSYSTEM=="virtio-ports", ATTR{name}=="org.qemu.guest_agent.0", TAG+="systemd", ENV{SYSTEMD_WANTS}+="qemu-guest-agent.service"
    EOF
