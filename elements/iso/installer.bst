# The image's /usr is digest-bound. Only overlay /etc and /var on the seed.
kind: manual
build-depends:
- core-deps/sandbox-tools.bst
- core/cosmic-icons.bst
- freedesktop-sdk.bst:components/findutils.bst
- freedesktop-sdk.bst:components/grep.bst
- freedesktop-sdk.bst:components/libqrencode.bst
- iso/client.bst
sources:
- kind: local
  path: files/live-iso/installer
variables:
  tree: '%{install-root}%{datadir}/cosmic-live-installer'
  strip-binaries: ''
config:
  install-commands:
  - |
    etc="%{tree}/etc" var="%{tree}/var"
    app="$var/opt/cosmic-installer"
    install -Dm755 -t "$app" %{libexecdir}/cosmic-install
    install -Dm644 -t "$app" daemon.py cleanup.py disks.py origin.py qr.py strength.py
    install -Dm755 origin.py "$etc/systemd/system-generators/cosmic-live-gpu"
    # The junction installs libraries in its multiarch directory, not our libdir.
    install -Dm644 /usr/lib/*/libqrencode.so.4 "$app/libqrencode.so"
    install -Dm644 -t "$var/usrlocal/share/applications" data/dev.cosmonaut.Installer.desktop
    # Match the Wayland application ID in both the live and first user sessions.
    install -Dm644 %{datadir}/icons/Cosmic/scalable/apps/system-software-install.svg \
      "$var/usrlocal/share/icons/hicolor/scalable/apps/dev.cosmonaut.Installer.svg"
    install -Dm644 -t "$etc/profile.d" data/cosmic-live.sh
    install -Dm644 -t "$etc/xdg/autostart" data/dev.cosmonaut.Installer.desktop
    install -Dm644 -t "$var/home/live/.local/share/applications" data/dev.cosmonaut.Installer.desktop
    install -Dm644 -t "$etc/dbus-1/system.d" data/dev.cosmonaut.Installer1.conf
    install -Dm644 -t "$etc/greetd" data/live.toml data/setup.toml
    install -Dm644 -t "$etc/systemd/system" data/cosmic-setup.service
    install -Dm644 -t "$etc/systemd/system/greetd.service.d" data/90-live.conf
    install -Dm644 -t "$etc/systemd/system" data/cosmic-installer.service data/cosmic-live-cleanup.service
    mkdir -p "$etc/systemd/system/multi-user.target.wants"
    ln -s ../cosmic-installer.service ../cosmic-live-cleanup.service "$etc/systemd/system/multi-user.target.wants/"
    install -Dm644 data/cosmic-live.tmpfiles "$etc/tmpfiles.d/cosmic-live.conf"
    install -Dm644 data/accountsservice-live "$var/lib/AccountsService/users/live"
    install -Dm644 /dev/null "$var/home/live/.config/cosmic-initial-setup-done"
    mkdir -p "$var/home/live/.config/systemd/user"
    for unit in gnome-keyring-daemon.service gnome-keyring-daemon.socket; do
      ln -s /dev/null "$var/home/live/.config/systemd/user/$unit"
    done
    (
      cd "%{tree}"
      find etc var \( -type f -o -type l \) ! -path 'var/home/live/*' -printf '/%p\n'
      echo /var/home/live
      echo /var/opt/cosmic-installer
    ) > paths
    LC_ALL=C sort paths > cleanup-paths
    grep -qx /etc/systemd/system/greetd.service.d/90-live.conf cleanup-paths
    grep -qx /etc/systemd/system/cosmic-live-cleanup.service cleanup-paths
    install -Dm644 -t "$app" cleanup-paths
