# xdg-terminal-exec - how GLib and others open Terminal=true launchers.
# Users override the default in ~/.config/xdg-terminals.list.
kind: manual

sources:
- kind: git_repo
  url: github:Vladimir-csp/xdg-terminal-exec.git
  track: 'v[0-9]*.[0-9]*.[0-9]*'
  ref: v0.14.4-0-g80d6ea72054089b59356919e0391a1395460788d

build-depends:
- core-deps/sandbox-tools.bst

depends:
- freedesktop-sdk.bst:public-stacks/runtime-minimal.bst

variables:
  strip-binaries: ''

config:
  install-commands:
  - install -Dm755 xdg-terminal-exec "%{install-root}%{bindir}/xdg-terminal-exec"
  - |
    install -d "%{install-root}%{datadir}/xdg-terminal-exec"
    echo com.system76.CosmicTerm.desktop > "%{install-root}%{datadir}/xdg-terminal-exec/xdg-terminals.list"
