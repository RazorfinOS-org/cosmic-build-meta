# pam_u2f + pamu2fcfg - security-key login. Opt-in: no PAM service uses it.
kind: autotools

sources:
- kind: tar
  url: yubico:pam-u2f/Releases/pam_u2f-1.4.0.tar.gz
  ref: a59927cea38ea8d91a6836a04e20fc629edde4204b16082f703f6db378e9c634

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst

depends:
- freedesktop-sdk.bst:components/libfido2.bst
- freedesktop-sdk.bst:components/linux-pam-base.bst
- freedesktop-sdk.bst:components/openssl.bst
- freedesktop-sdk.bst:components/systemd-libs.bst
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  conf-local: >-
    --with-pam-dir=%{libdir}/security
    --disable-man

config:
  install-commands:
    (>):
    # The release ships built man pages; regenerating them needs AsciiDoc.
    - install -Dm644 man/pamu2fcfg.1 "%{install-root}%{mandir}/man1/pamu2fcfg.1"
    - install -Dm644 man/pam_u2f.8 "%{install-root}%{mandir}/man8/pam_u2f.8"
