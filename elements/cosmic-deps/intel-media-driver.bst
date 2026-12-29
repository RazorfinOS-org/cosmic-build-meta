# Intel video decode (iHD). The SDK builds it as a Flatpak extension, so its
# private library directory needs adding to the host linker path.
kind: manual

build-depends:
- core-deps/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:extensions/platform-vaapi-intel/intel-media-driver.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - |
    install -d "%{install-root}%{sysconfdir}/ld.so.conf.d"
    echo '%{prefix}/lib/%{abi}/dri/intel-vaapi-driver/lib' \
      > "%{install-root}%{sysconfdir}/ld.so.conf.d/intel-vaapi-driver.conf"
