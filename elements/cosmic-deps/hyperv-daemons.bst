# Hyper-V guest daemons: host-visible guest info and IP injection (KVP),
# snapshot freeze (VSS) and host-to-guest file copy (x86_64 only).
# Pinned with core-deps/linux-fdsdk.bst by scripts/update_sources.py; they use
# only stable kernel ABI, so the same build serves the gaming kernel.
kind: manual

sources:
- kind: git_repo
  url: kernel:pub/scm/linux/kernel/git/stable/linux.git
  track: v7.3*
  exclude:
  - v7.3-rc*
  ref: v7.3.11-0-g5e357b17c0c27529e0b1b9f1cf9abac3050b4d6f
- kind: local
  path: files/hyperv
  directory: cosmic-hyperv

build-depends:
- freedesktop-sdk.bst:bootstrap/linux-headers.bst
- freedesktop-sdk.bst:public-stacks/buildsystem-make.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

runtime-depends:
- freedesktop-sdk.bst:components/networkmanager.bst

variables:
  hv-make: >-
    make -C tools/hv
    ARCH=%{arch}
    sbindir=%{bindir}
    libexecdir=%{prefix}/libexec
    sharedstatedir=/var/lib

config:
  build-commands:
  - '%{hv-make}'

  install-commands:
  - '%{hv-make} DESTDIR="%{install-root}" install'
  # Upstream's helpers need network-scripts and ifup; ours use NetworkManager.
  - install -m755 -t "%{install-root}%{prefix}/libexec/hypervkvpd" cosmic-hyperv/hv_get_dhcp_info cosmic-hyperv/hv_get_dns_info cosmic-hyperv/hv_set_ifconfig
  - rm -rf "%{install-root}/var"
  - install -Dm644 cosmic-hyperv/hyperv-daemons.conf "%{install-root}%{prefix}/lib/tmpfiles.d/hyperv-daemons.conf"
  - install -Dm644 cosmic-hyperv/70-hyperv-daemons.rules "%{install-root}%{prefix}/lib/udev/rules.d/70-hyperv-daemons.rules"
  - install -Dm644 -t "%{install-root}%{prefix}/lib/systemd/system" cosmic-hyperv/hypervkvpd.service cosmic-hyperv/hypervvssd.service

  (?):
  - arch == "x86_64":
      install-commands:
        (>):
        - install -Dm644 -t "%{install-root}%{prefix}/lib/systemd/system" cosmic-hyperv/hypervfcopyd.service
        - install -Dm644 cosmic-hyperv/80-hyperv-daemons.preset "%{install-root}%{prefix}/lib/systemd/system-preset/80-hyperv-daemons.preset"
