# Z shell -- the image's default login shell (wired via
# oci/integration/shell-defaults.bst). Not packaged by FDSDK 25.08; built
# from the release tarball. ncurses comes from bootstrap/ncurses.bst.
kind: autotools

build-depends:
- freedesktop-sdk.bst:public-stacks/buildsystem-autotools.bst
- freedesktop-sdk.bst:bootstrap/ncurses.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst
- freedesktop-sdk.bst:bootstrap/ncurses.bst

variables:
  # etcdir=/etc so the global zprofile/zshrc from shell-defaults are read.
  # gdbm/pcre modules disabled: not needed for an interactive shell, and
  # they would add deps FDSDK doesn't ship.
  conf-local: >-
    --enable-etcdir=%{sysconfdir}
    --enable-fndir=%{datadir}/zsh/functions
    --enable-site-fndir=%{datadir}/zsh/site-functions
    --enable-function-subdirs
    --with-tcsetpgrp
    --disable-gdbm
    --disable-pcre

sources:
- kind: tar
  # Not zsh.org: it moves each release once the next one is out.
  url: zsh:5.9.3/zsh-5.9.3.tar.xz
  ref: 460a07591097aab196da8befad6941e9495bd8412d1470e2fc3fac6b74d40c26
