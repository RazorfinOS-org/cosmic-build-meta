# cosmic-build-meta

The [COSMIC](https://github.com/pop-os/cosmic-epoch) desktop as a **bootc/OCI image** and **bootable Live ISO**, built with [BuildStream 2.x](https://buildstream.build/) on top of [freedesktop-sdk](https://freedesktop-sdk.io/). The new live migration path is experimental. Also consumable as a BuildStream **junction** by downstream OS-image projects.

![Cosmic Desktop](docs/images/cosmic-desktop.png)

## Status

- **Two GPU variants × an optional gaming axis** = four images. `cosmic` (Mesa, default) and `cosmic-nvidia` (NVIDIA proprietary driver, open kernel modules, EGL/GBM userspace, device-node and logind/udev glue) build from the same BST graph; only the top-level image stack differs. The `gaming` project option (`-o gaming true`, or `COSMIC_GAMING=true` in the Justfile) layers the gaming stack onto either GPU variant, producing `cosmic-gaming` and `cosmic-nvidia-gaming`.
- **Gaming variant** (opt-in) inspired by Bazzite/OpenGamingCollective: adds the gaming stack **and swaps the kernel** for the Open Gaming Collective build (sched_ext schedulers, ntsync, handheld enablement) via a freedesktop-sdk junction override of `components/linux.bst` → `core-deps/linux-ogc.bst`. The stack itself is native Steam launcher/bootstrap, native gamescope + OGC game-mode session, host GameMode, Steam/controller udev rules, SDL controller DB, native MangoHud/vkBasalt, InputPlumber, Vulkan discovery glue, SDL/audio/input compatibility libraries, and first-boot Flathub preinstalls for Lutris, Heroic, Bottles, ProtonPlus, Protontricks, and GOverlay. The variant has been built and boot-tested end-to-end with the gaming stack present; broad gameplay validation is still pending. The default (non-gaming) image no longer ships Steam.
- **Bootable image** (`bootable.raw`): boots into `cosmic-initial-setup` → `cosmic-greeter` → user session under QEMU + KVM + OVMF.
- **Live ISO**: hybrid UEFI media with a native libcosmic client. The installer migrates the running Btrfs filesystem and hands the seat to COSMIC Initial Setup, without asking the user to reboot. The x86_64 Mesa ISO has passed offline QEMU boot, migration and standalone disk boot, including passphrase and virtual TPM 2.0 installs. The native account creation and login flow has also been exercised in a plain-disk VM. Physical hardware and Secure Boot remain unverified; use disposable VMs.
- **CI**: builds four OCI images, verifies signatures and provenance, and requires both standard and gaming media to pass QEMU installation checks before moving `nightly`.

**Known caveats**

- Dynamic VM resolution resize is broken pending [smithay PR #1923](https://github.com/Smithay/smithay/pull/1923) being picked up by cosmic-comp's pinned rev. We work around it by pinning a fixed mode via a default `outputs.ron` ([cosmic-epoch #1351](https://github.com/pop-os/cosmic-epoch/issues/1351)).
- Cold builds can take hours. `project.conf` configures anonymous cache reads; CI can also use an authenticated remote executor.
- Only x86_64 has been built end-to-end. aarch64 and riscv64 are wired in `project.conf` but untested.
- First-login per-user setup wizard is suppressed (settings configured in OEM mode don't carry over).
- Gaming images are build/boot-tested and the expected stack is present, but actual gameplay/per-game compatibility has not been broadly validated yet.

## Quick start

**Requirements**

- [podman](https://podman.io/) (rootful)
- [just](https://github.com/casey/just)
- ~50 GB free disk space (image build); ~80 GB if you also build the Live ISO
- For VM tests: `qemu-system-x86_64`, OVMF firmware and access to `/dev/kvm`. Python 3.11+ for the scripts; `skopeo` for external OCI sources.

### Bootable image (qemu-runnable raw disk)

```sh
just build                      # multi-hour cold build; loads OCI image into rootful podman
just generate-bootable-image    # `bootc install to-disk` into a 30 GB sparse raw file
just boot-vm                    # QEMU + KVM + OVMF, GTK display
```

For the NVIDIA variant, build and load the variant-specific image tag:

```sh
just build-variant cosmic-nvidia     # loads ghcr.io/razorfinos-org/cosmic-nvidia:nightly locally
COSMIC_VARIANT=cosmic-nvidia just generate-bootable-image
just boot-vm
```

For the gaming variant, set `COSMIC_GAMING=true` on any recipe. It applies to every `bst` invocation, so it composes with the GPU variant:

```sh
COSMIC_GAMING=true just build                                    # cosmic-gaming
COSMIC_GAMING=true just build-variant cosmic-nvidia              # cosmic-nvidia-gaming
```

Gaming builds get a `-gaming`-suffixed local image name and tag so they never collide with the non-gaming build of the same element path.

`just build` is incremental — once warm, only changed elements rebuild.

### Live ISO (installer medium)

```sh
just validate                   # unit tests, pin checks and production graphs
just check-installer            # compile and package the native client and service
just iso                        # local OCI graph → .build-iso/cosmic-live.iso
just test-iso                   # offline QEMU: USB, optical, migration, standalone boot
just test-iso-encrypted         # passphrase + TPM 2.0 (also needs swtpm)
```

`just iso IMAGE ORIGIN` instead imports a skopeo source such as `docker://ghcr.io/razorfinos-org/cosmic-nvidia@sha256:…` and records a **tagged** update origin such as `ghcr.io/razorfinos-org/cosmic-nvidia:nightly`. The local command trusts its input; CI verifies it first. Use an image built with the migration-capable initramfs: pre-migration nightlies lack zram in the initramfs and are rejected even if correctly signed. `just iso` replaces `.build-iso/` on each run. Local builds need enough tmpfs space for the unpacked deployment.

`just test-iso` allocates a disposable 40 GiB sparse disk, never a host block device. The guest checks the live session, migrates via D-Bus, checks the same boot ID and setup session, then powers down for a separate boot without the ISO. Logs go to `build/iso-logs/`. This runs the plain disk path. `just test-iso-encrypted` repeats installation and standalone boot with a test passphrase and then a disposable `swtpm` TPM 2.0. It checks LUKS unlock and the recovery key without printing either. The guest drives installation through D-Bus; it does not click through the wizard, create an account or exercise Secure Boot. The legacy `build-iso` and `boot-iso` recipes use a different installer and are not release tests.

### Reviewing the installer UI

The wizard uses the same centered title, content column and bottom actions as COSMIC Initial Setup. Choose a disk, then select **Next**. Refreshing clears the selection. **Review** never writes to disk; only **Erase disk and install** starts the transaction. Tab and Shift+Tab move focus, Enter activates a button and Escape goes back before installation.

To review the libcosmic views without a VM, check out the pinned workspace to a fresh directory. This requires a host Rust toolchain and the workspace's native build dependencies. The tests use an offscreen renderer, synthetic disks and an empty QR placeholder, never the system service. They exercise both themes, a custom accent, high contrast, compact windows and fractional scaling. Set `LC_MESSAGES=es_ES.UTF-8` to check Spanish.

```sh
just bst source checkout --deps none --directory /src/build/installer-preview iso/client.bst
(
  export COSMIC_INSTALL_SNAPSHOTS="$PWD/build/installer-views"
  cd build/installer-preview/iso-client
  cargo test --frozen -p cosmonaut-installer --bin cosmic-install \
    --features libcosmic/a11y,libcosmic/dbus-config,libcosmic/multi-window
)
```

Compare the resulting PPMs with the actual ISO: the compositor, desktop wallpaper, active monitor scale, real QR, and second-session handoff need a live test. Never publish captures containing a passphrase, a recovery key, or its QR code.

**Screen reader limitation:** In the live VM, Orca starts but the pinned `iced_winit` backend exposes only the installer frame to AT-SPI. Enabling `libcosmic/a11y` and testing Tab navigation do not establish screen reader support. Before relying on Orca, verify that it announces the selected disk, encryption method, and erase action, and that it does not read passphrases or the recovery key aloud automatically.

### Debugging the running VM / Live ISO

- `build/console.log` (developer VM) and `build/iso-console-<variant>.log` (legacy ISO) capture serial output. The new ISO uses guest-only test credentials and logs to `build/iso-logs/`.
- `build/debug-shell.sock` is for the developer VM only. The ISO does not enable a debug shell. To connect to the developer VM:
  ```sh
  socat - UNIX-CONNECT:build/debug-shell.sock
  ```
  Useful when the graphical session is broken and the journal is the only way in.
- QEMU monitor: `Ctrl-A` then `C` in the `boot-vm` terminal, or `socat - UNIX-CONNECT:build/iso-qemu-<variant>.sock` for the ISO.
- `cosmic-debug-dump` is installed in both bootc images and both Live ISOs. From a debug shell, run `cosmic-debug-dump --upload` to capture logind/session state, DRM clients, NVIDIA userspace/device nodes, and relevant journals.

`just --list` shows every recipe.

## Customising

| Env var | Default | Effect |
|---|---|---|
| `BST_ARCH` | host arch | BST `arch` option, passed as `--option arch` to every `bst` invocation. |
| `COSMIC_GAMING` | `false` | Build the gaming variant. Passed as `--option gaming` to every `bst` invocation; adds `gaming/deps.bst` to the stack and swaps the kernel for the OGC build. Composes with the GPU variant and suffixes the local image name/tag with `-gaming`. |
| `BST2_IMAGE` | pinned `bst2:8fe67f04…` | Container image used to run BST. Pinned by SHA for reproducibility; bump when upstream rolls a new tag. |
| `COSMIC_VM_MEMORY` | `4G` | RAM passed to QEMU (`boot-vm` only; `boot-iso` is hard-coded to 32 GB to fit the live env's tmpfs root). |
| `COSMIC_VM_CPUS` | `4` | vCPU count for `boot-vm`. |
| `COSMIC_VM_XRES` / `COSMIC_VM_YRES` | `1680` / `1050` | Initial guest resolution. Must agree with `files/oci/cosmic-defaults/outputs.ron` — the Justfile vars only affect QEMU, not cosmic-comp's mode pick. |
| `COSMIC_OVMF_CODE` / `COSMIC_OVMF_VARS` | `/usr/share/edk2/ovmf/OVMF_{CODE,VARS}.fd` | OVMF firmware paths. Override on Debian (`/usr/share/OVMF/…`) or Arch (`/usr/share/edk2-ovmf/x64/…`). |
| `COSMIC_FILESYSTEM` | `btrfs` | Root filesystem for the bootable image (`btrfs` / `xfs` / `ext4`). |
| `COSMIC_IMAGE_REGISTRY` | `ghcr.io/razorfinos-org` | GHCR namespace; each variant is its own package under it, matching the `org.opencontainers.image.ref.name` annotation so `bootc upgrade` resolves the same ref post-install. |
| `COSMIC_VARIANT` | `cosmic` | Variant used by the variant-less dev recipes (`just bootc`, `just generate-bootable-image`); gaming applies via `COSMIC_GAMING`. |
| `COSMIC_IMAGE_TAG` | `nightly` | Image tag, used as-is on every variant's package. Main builds stage candidates and sign their digests before promotion; PRs do not push images. |
| `COSMIC_BOOTABLE_IMAGE` | `build/bootable.raw` | Path of the sparse raw disk image. |
| `COSMIC_BOOTABLE_SIZE` | `30G` | Size of the sparse fallocate. |
| `COSMIC_INSTALL_TARGET` | `build/install-target.raw` | Sparse target disk attached as `/dev/vdb` to `boot-iso` so cosmonaut-installer has somewhere to install onto. |
| `COSMIC_INSTALL_TARGET_SIZE` | `60G` | Sparse size of the install target. |
| `COSMIC_TPM` | unset | Set to `1` on `boot-iso` / `boot-iso-headless` to attach an emulated TPM2 via `swtpm`. State persists in `build/swtpm-state-<variant>/` across boots so TPM2-LUKS unseal works on reboot. Requires `swtpm` on the host. Use to test cosmonaut-installer's TPM2-LUKS install variants. |

## Using as a junction

Downstream OS-image projects can consume cosmic-build-meta as a BuildStream junction.

**`elements/cosmic-build-meta.bst`** — declare the junction:

```yaml
kind: junction

sources:
- kind: git_repo
  url: github:RazorfinOS-org/cosmic-build-meta.git
  track: main
  ref: <commit-ref>

config:
  # Pin our freedesktop-sdk junction to the one cosmic-build-meta uses,
  # so the build graph doesn't end up with two divergent FDSDK copies.
  overrides:
    freedesktop-sdk.bst: cosmic-build-meta.bst:freedesktop-sdk.bst

  # Optional: build cosmic-build-meta's integrated gaming variant. This
  # appends gaming/deps.bst to oci/cosmic/stack.bst and swaps FDSDK's kernel
  # for core-deps/linux-ogc.bst through the junction override.
  # options:
  #   gaming: true
```

**Depend on a public stack**:

```yaml
# Full desktop with all apps
depends:
  - cosmic-build-meta.bst:core/public-stacks/cosmic-full.bst

# Or just the session, no apps
depends:
  - cosmic-build-meta.bst:core/public-stacks/cosmic-session.bst

# Or add the host gaming stack to a downstream image
# (native Steam bootstrap, gamescope, GameMode, controller rules, etc.)
depends:
  - cosmic-build-meta.bst:core/public-stacks/cosmic-full.bst
  - cosmic-build-meta.bst:gaming/public-stacks/gaming-core.bst

# Or include the curated non-Steam gaming Flatpak preinstalls too
depends:
  - cosmic-build-meta.bst:core/public-stacks/cosmic-full.bst
  - cosmic-build-meta.bst:gaming/public-stacks/gaming-full.bst

# Or cherry-pick individual components
depends:
  - cosmic-build-meta.bst:core/cosmic-comp.bst
  - cosmic-build-meta.bst:core/cosmic-panel.bst
```

The explicit `gaming/public-stacks/*` elements can be consumed as normal add-on stacks. Set the junction `gaming: true` option when you want cosmic-build-meta's integrated gaming image behavior as well: the OGC kernel swap, gaming `os-release` variant metadata, and automatic inclusion from `oci/cosmic/stack.bst`.

**Public stacks**:

| Stack | Contents |
|---|---|
| `core/public-stacks/cosmic-session.bst` | Compositor, session, shell, greeter, icons, wallpapers |
| `core/public-stacks/cosmic-apps.bst` | Files, Edit, Terminal, Store, Settings, Player, Notifications, OSD |
| `core/public-stacks/cosmic-full.bst` | Session + apps |
| `gaming/public-stacks/gaming-core.bst` | Host gaming support: native Steam launcher/bootstrap, native gamescope + OGC game-mode session, GameMode, Steam/controller udev rules, SDL controller DB, MangoHud/vkBasalt, InputPlumber, Vulkan discovery glue, SDL/audio/input compatibility libraries |
| `gaming/public-stacks/gaming-full.bst` | `gaming-core` + curated Flathub preinstalls for Lutris/Heroic/Bottles/Proton tools/GOverlay |

If you need cargo2-vendored elements (every `core/cosmic-*` is one), register the `cargo2` source plugin in your downstream `project.conf` the same way `cosmic-build-meta` does. If you only consume the pre-built `oci/cosmic/image.bst` artifact, you can skip that.

The legacy `installer/cosmic-images-json.bst` element exists specifically so downstream consumers can override the cosmonaut-installer image picker without touching anything else under `installer/` — re-define the element in your project to ship your own catalog and `default_image`.

## Project layout

```
elements/
  freedesktop-sdk.bst            Junction to FDSDK 26.08
  core/                          COSMIC binaries (compositor, shell, apps, greeter)
  core-deps/                     Build deps not in FDSDK (greetd, just, libdisplay-info, oniguruma, linux-ogc, …)
  cosmic-deps/                   Runtime system stack (base, fonts, networking, audio, bootc, …)
  cosmic-deps-nvidia/            NVIDIA driver stack (nvidia.ko build, userspace, EGL-Wayland, modprobe glue)
  gaming/                        Opt-in gaming variant (`-o gaming true`): Bazzite/OGC-inspired layer — native Steam,
                                 native gamescope + OGC session, GameMode, controller rules/data, MangoHud/vkBasalt,
                                 InputPlumber, Vulkan glue, host compatibility libs, non-Steam gaming Flatpak preinstalls.
                                 The option also swaps the kernel via the freedesktop-sdk.bst junction override.
  iso/                           Btrfs seed builder, sandbox tools and native installer
  installer/                     Legacy ISO assembly: live-image (systemd-repart), live-extras (autologin / live-only
                                 polkit), cosmonaut-installer (libcosmic GUI + DBus daemon), images.json catalog
  oci/                           Bootc/OCI image assembly chain
    cosmic/                      Default Mesa image (stack, filesystem, image, init-scripts)
    cosmic-nvidia/               NVIDIA variant image
    cosmic-live/                 Composed Live env root (cosmic stack + installer drop-ins)
    cosmic-nvidia-live/          Composed Live env root for the NVIDIA variant
    integration/                 Branding, presets, bootc config, tuning drop-ins
  plugins/                       Junctions for buildstream-plugins{,-community}
files/
  initramfs/                     Vendored generate-initramfs script tree + module set
  installer/                     Live env drop-ins: greetd autologin, networkd, sysusers, repart partitions, images.json
  linux-ogc/                     Vendored FDSDK kernel config pass + OGC config fragments for core-deps/linux-ogc.bst
  oci/                           Branding, presets, greetd/PAM config + kiosk wrappers, tmpfiles, sysusers, tuning, debug tools
plugins/
  local/sources/cargo2.py        cargo2 plugin with git-submodule support
  local/elements/collect_initial_scripts.py
                                 Vendored from FDSDK (MIT, attribution preserved)
include/
  aliases.yml                    URL aliases (github / github-media / github-raw / crates / pypi / …)
  live-image-common.yml          Legacy ISO sysroot-prep/repart scaffolding for both variants
project.conf                     BST config: RUSTFLAGS, plugin registrations, manual element env
Justfile                         Podman wrapper for bst commands + image / ISO / VM lifecycle recipes
.github/workflows/               build.yml (four-image matrix, GHCR push, cosign signing) + iso.yml (ISO dispatch)
docs/images/                     README screenshots
```

## Architecture notes

**Rust components**. Every `core/cosmic-*.bst` is `kind: manual` running `just build-release` and `just install` from the upstream COSMIC repo. Cargo dependencies are vendored offline via `kind: cargo2` source — our local fork of `cargo2.py` adds git-submodule support that upstream doesn't have.

**Bootc/OCI image**. `elements/oci/cosmic/{stack,filesystem,image,init-scripts}.bst` mirrors the `oci/gnomeos/` shape from gnome-build-meta. The final assembly squashes layers with `podman build --squash-all` (see `just load-image`) to work around bootc 1.15's splitstream EOF on multi-layer images.

**NVIDIA variant**. `oci/cosmic-nvidia/stack.bst` depends on the full default stack and adds `cosmic-deps-nvidia/deps.bst`. The NVIDIA stack builds the pinned `.run` bundle's open kernel modules and proprietary userspace, including GLVND/EGL/GBM JSONs, SONAME links, the `gbm/nvidia-drm_gbm.so` backend symlink, `nvidia-smi`, `nvidia-modprobe`, GSP firmware, and `nvidia-persistenced`. The integration commands re-run `depmod` against the composed root so the NVIDIA modules (`nvidia`, `nvidia-modeset`, `nvidia-drm`, `nvidia-uvm`) join the in-tree module dep graph. nouveau is blacklisted; `nvidia-drm.modeset=1` and `fbdev=1` are set; NVIDIA PCI/DRM devices get Pop/Fedora-style `seat` / `master-of-seat` udev tags; `nvidia-modprobe` and a fallback systemd service create `/dev/nvidia*` auxiliary nodes.

**Gaming variant**. The `gaming` project option (`-o gaming true`) is a single boolean threaded through the whole graph rather than a parallel element tree. Conditionally it (1) appends `gaming/deps.bst` to `oci/cosmic/stack.bst`, (2) rewrites `VARIANT`/`VARIANT_ID` in `os-release`, and (3) swaps `components/linux.bst` → `core-deps/linux-ogc.bst` via the `freedesktop-sdk.bst` junction override. Routing the kernel swap through the junction override means every consumer of `components/linux.bst` — `cosmic-deps/base.bst`, `oci/initramfs.bst`, and critically `cosmic-deps-nvidia/nvidia-drivers.bst`, which compiles the NVIDIA modules against the kernel build tree — resolves to the OGC kernel automatically, so module/kernel co-versioning holds by construction in the nvidia+gaming combination. `linux-ogc.bst` reproduces FDSDK's `components/linux.bst` artifact contract exactly (vmlinuz/config at `%{bootdir}`, modules + `build` symlink under `/usr/lib/modules/<kver>/`), swapping in OGC's stable-tree fork and its `ogc.config.set/unset` fragments (sched_ext schedulers, ntsync, BTF, handheld enablement). Because it's the same element paths, the gaming axis composes freely with the GPU axis to give four images.

**Live ISO**. `elements/iso/live.bst` combines the image's EFI boot files and composefs deployment with a read-only Btrfs seed using `systemd-repart --el-torito=yes`. An extra initramfs adds `/dev/zram0` for session writes. The installer overlays only `/etc` and `/var`; it does not rebuild the image's `/usr`.

**Installation**. `files/cosmic-installer/cosmic-install.rs` calls `dev.cosmonaut.Installer1` on the system bus. The daemon rechecks disk identity and partitions the whole target, optionally using LUKS with a passphrase or TPM. After adding the target to Btrfs and at least seven seconds of progress, the client displays a full-screen transition. A separate greetd instance starts COSMIC Initial Setup on tty2. The service checks the active seat, compositor and wizard before retiring the live desktop on tty1. If setup cannot start, the service returns to tty1 and completes migration so the user can save the key and restart into setup. The installer removes zram and the seed, enables fs-verity and prepares the ESP. The new user's client reconnects for progress, recovery-key acknowledgement and application download status. The recovery key is available as text and a QR code; the installer forgets it on acknowledgement. The normal boot configuration stays on tty1. Keep the media attached until the client confirms completion, and save the recovery key before powering down. First installed boot removes the live account and installer. On non-NVIDIA hardware, the NVIDIA image's update origin switches to the corresponding Mesa package.

**LFS overlays**. cosmic-wallpapers, cosmic-greeter, and cosmic-initial-setup ship media via Git LFS. We disable LFS smudge globally inside the BuildStream container (cargo2 vendoring otherwise breaks on synthetic crate trees), so each LFS-tracked file is layered back in via a `kind: remote` source pointing at `media.githubusercontent.com/media/…` — the `github-media:` URL alias. The `ref:` for each `kind: remote` is the LFS oid sha256, which equals the SHA256 of the file content — exactly what BST expects.

## Known build workarounds

| Component / area | Workaround | Reason |
|---|---|---|
| All Rust elements | `RUSTFLAGS="-C link-arg=-fuse-ld=lld"` in `project.conf` | FDSDK sandbox requires lld |
| All `kind: manual` | Centralised `PKG_CONFIG_PATH` in `project.conf` `elements.manual.environment` | Sandbox doesn't set it by default |
| All `kind: manual` Rust | `gcc-base.bst` + `binutils.bst` build-deps | Need `crtbeginS.o` and an assembler |
| cargo2 plugin | Local fork (`plugins/local/sources/cargo2.py`) with submodule support | Upstream cargo2 doesn't fetch git submodules |
| cargo2 vendoring | LFS smudge disabled globally in `Justfile` | LFS smudge filter breaks crate-tree fetches with HangupException |
| LFS-backed media (wallpapers, greeter background, theme thumbnails, layout icons, cities database) | `kind: remote` overlay per file from `github-media:…` | Otherwise pointer files ship instead of real blobs |
| cosmic-comp / cosmic-session / cosmic-settings-daemon / cosmic-workspaces-epoch / xdg-desktop-portal-cosmic | `kind: manual` not `kind: make` | Upstream Makefiles expect `vendor.tar` from `VENDOR=1`, doesn't exist with cargo2 vendoring |
| All Rust builds | `cargo build --release --offline --frozen` (not `--locked`) | `--locked` rejects sandboxed/vendored builds |
| Double-slash URLs | `bst source track` with refreshed Cargo.lock | cargo2 `translate_url()` normalises `pop-os//cosmic-protocols` to single slash; refresh restores the doubled form |
| greetd | `sed` patch enabling nix's `feature` cargo feature on agreety | Vendored nix 0.28 default features don't resolve offline; agreety uses `utsname` gated on that feature |
| greetd | URL must not have `.git` suffix inside container | sr.ht git-fetch quirk |
| cosmic-greeter | `VERGEN_IDEMPOTENT=true` + `libinput.bst` in `depends` | vergen build script needs git; linker needs `-linput` |
| cosmic-edit | `RUSTONIG_SYSTEM_LIBONIG=1` + `oniguruma.bst` build-dep | Use system oniguruma instead of bundled git submodule |
| Sandbox tooling | `findutils.bst`, `sed.bst`, `make.bst` added per-element as needed | FDSDK runtime image is minimal |
| Bootc image | `podman build --squash-all` after `bst artifact checkout` | bootc 1.15 splitstream EOF on multi-layer images |
| Legacy ISO setuid bits | Explicit `chmod 4755` on `pkexec`/`sudo`/`su`/etc. in `include/live-image-common.yml` | BST's compose step strips setuid; the bootc image dodges via fakecap+build-oci, the live env packs straight to EROFS without it |
| Legacy ISO `/etc/shadow` | Synthesise from `/etc/passwd` at image-build time in `include/live-image-common.yml` | FDSDK sysusers leaves `/etc/shadow` empty; without entries, PAM AUTHINFO_UNAVAIL kills greetd |
| QEMU display | `files/oci/cosmic-defaults/outputs.ron` preset pinning Virtual-1 to 1680×1050 + tmpfiles `C` copy into `~cosmic-{initial-setup,greeter}/.local/state/cosmic-comp/` | smithay PR #1923 unmerged in cosmic-comp; without it the compositor ignores virtio-gpu hot-plug mode changes |
| First-login wizard re-run | Empty `/etc/skel/.config/cosmic-initial-setup-done` | accountsservice → useradd -m honours `/etc/skel`; the marker makes the autostart exit immediately |
| Quiet boot | `quiet loglevel=3 systemd.show_status=false rd.udev.log_level=3 vt.global_cursor_default=0` kargs + drop `console=tty0` | Avoid kernel/systemd scroll competing with cosmic-comp on the GTK display |
| `bst source track` re-tag wart | Manual describe-string bump after auto-PR | When upstream re-tags an unchanged commit, BST short-circuits because the commit hash didn't change — leaves the older `epoch-X.Y.Z` describe string |

## Supported architectures

- **x86_64** — primary target for the live ISO and QEMU installation tests.
- **aarch64** — wired in `project.conf` `go-arch`, experimental still under development
- **riscv64** — experimental, wired, experimental still under development

## CI & releases

`build.yml` requires validation and four image builds for code PRs. `Build OK` allows only confirmed documentation-only PRs to skip image builds. Two jobs each build Mesa and NVIDIA with the same kernel, then boot each ISO as USB and optical media, migrate it in QEMU, and boot the resulting disk. Standard Mesa also exercises passphrase and TPM unlock. These are virtio guests; booting NVIDIA media tests the non-NVIDIA fallback, not an actual NVIDIA card. Reproduce with `just test-pr-images` and `COSMIC_GAMING=true just test-pr-images` (needs `jq` and the VM prerequisites above; replaces `.build-iso/`).

Main builds run on push, weekly or on demand. They stage each variant at `ghcr.io/razorfinos-org/<image>:sha-<commit>-<run-id>`, sign by digest and attest provenance. Use `python3 scripts/channel.py verify cosmic nightly` with `skopeo`, `cosign` and authenticated `gh` to verify a published image.

`iso.yml` builds standard and gaming media from the corresponding verified NVIDIA manifests. It compares each ISO receipt with its input digest and update tag, runs the VM tests, then uploads the ISO, receipt, checksum list and Sigstore bundle as workflow artifacts. Signing the checksum list is **not** UEFI Secure Boot signing.

`promote.yml` moves `nightly` only after both media tests pass. Manual `testing` takes a successful main build run ID; `stable` takes a successful testing promotion run ID; `rollback` takes the ID of the desired prior stable promotion. Configure required reviewers on the `stable` GitHub environment. Promotions use retained `channel-receipt` artifacts, verify all four signatures and source commits, and retag manifests without rebuilding. Bootstrap is only for an entirely absent channel. GHCR has no multi-package transaction: a failed write triggers best-effort restoration. Inspect `channel.json` and all four tags after interruption or failed restoration.

`just track-gaming` refreshes both kernels and derives Gamescope gitlinks and Meson wraps from one tag. `just track-nvidia VERSION SHA256` updates the driver fields together and checks the download. `just validate` checks pin consistency and resolves the resulting graphs; it is not a substitute for building both NVIDIA kernel module sets.

PR and ISO builders read public Bluefin and freedesktop-sdk artifact and source caches on port 11001, including for junctions. They receive no CAS credentials or remote execution access. Five parallel PR jobs check the app, session, installer/bootc and two kernel groups for misses. `scripts/pr_cache.py` transfers selected BST artifacts through a network-isolated Unix-socket CAS, not the whole runner cache. The one-day GitHub artifacts are untrusted: import them **only within the same PR run**, never in a privileged workflow. Re-run all jobs if they expire. No PR job saves a shared cache or publishes to GHCR.

Only trusted main image builds can use authenticated Bluefin remote execution and cache writes on port 11002. They can also reuse per-image `actions/cache` entries. A cold public cache still means local compilation; the six-hour hosted job limit applies to each job independently.

## Credits

The bootc/OCI pipeline is heavily inspired by [gnome-build-meta](https://gitlab.gnome.org/GNOME/gnome-build-meta). The `elements/oci/` directory layout, `files/initramfs/generate-initramfs` script tree, and `plugins/local/elements/collect_initial_scripts.py` were vendored from there with attribution preserved in their source files.

The cargo2 source plugin is forked from [buildstream-plugins-community](https://gitlab.com/buildstream/buildstream-plugins-community) with git-submodule support added locally.

The live image builder, migration daemon and VM harness adapt [Dakota](https://github.com/projectbluefin/dakota) (`ac18d90f`; see `files/live-iso/LICENSE.dakota`). The new client uses the pinned libcosmic workspace from [cosmonaut-installer](https://github.com/razorfinos-org/cosmonaut-installer), whose original engine remains available only on the legacy media.
