# COSMIC CI and releases

The integration branch is `main`. `nightly`, `testing` and `stable` are registry tags, not branches. The build and preview flow is adapted from [Dakota at 6fa94a3d](https://github.com/projectbluefin/dakota/blob/6fa94a3d92def77aed4399b71bed0a1d50131c0c/.github/workflows/build.yml).

## What runs

| Trigger | Work |
| --- | --- |
| PR or merge queue | `check.yml` runs workflow and shell lint, unit tests, pin checks and BuildStream graph resolution. No image compilation or credentialed cache access. |
| `build` on a same-repository PR | `build.yml` rechecks the current head, repository, label and open state, builds standard then gaming, exports four `:pr-N` images, tests the published digests and updates one preview comment. Further commits on the labelled PR queue again. |
| Fork PR | Validation only. A `build` label on a fork cannot authorize the build and fails `Build OK`; remove the label. |
| PR closes | `pr-cleanup.yml` waits behind preview writers, checks that the PR is still closed, then removes its temporary downloads and GHCR versions whose **only** tag is `pr-N`. Shared versions are left intact. |
| Non-documentation push to `main` or manual build of `main` | Build all four images into Bluefin CAS. `publish.yml` consumes a successful current-main build, not a PR artifact or PR tag. |
| 03:00 UTC daily | `daily-iso.yml` runs `iso.yml` against published `nightly` digests. It can also target `testing` or `stable` manually. |

`Build OK` is the required PR status. It requires validation and, when requested, the current remote build. Like Dakota, the standard base image is required; the PR build retries required targets alone if NVIDIA fails. COSMIC additionally requires the installer tools. The PR gaming build is best effort. Preview export, download availability and VM checks report independently and do not hold the required check. A successful `Build OK` is not a claim that every preview passed. On main, **all four** builds, signatures and provenance records plus both live installation jobs are required for nightly promotion.

The `build` label authorizes future commits on the same branch until removed. Apply it only to branches whose authors you trust with the build infrastructure. Removing the label does not terminate an already running job. A fork must first be reviewed and brought onto a trusted repository branch for a credentialed build.

## Shared BuildStream execution

`cosmic-bst-build-global` is a FIFO, not a cancel-and-restart group. Unlabelled validation runs outside that queue. The two build jobs use `max-parallel: 1`. Each builds Mesa and NVIDIA together; the second kernel family reuses the first family's shared artifacts. The standard job also builds `iso/tools.bst`. The remote executor banner is required even on a warm build. The build logs and step summaries distinguish pulls from build operations.

The build job publishes BuildStream artifacts, sources and action results directly to the shared backend. A colocated builder uses `/run/casd/casd.sock` when present. Otherwise it uses `https://cache.projectbluefin.io:11002` with mTLS. The runner's casd proxies storage, so execution payloads need not make a round trip through the workflow. Local developer builds retain the public mirrors in `project.conf`.

Export and test jobs never mount the shared socket or enable remote execution or pushes. They use authenticated mTLS fetches. `export-images` pulls only the completed OCI artifacts. The ISO sandbox fetches the standard tools and their runtime closure, not a second OS build. A missing artifact is an error, not a reason to compile on a signing runner. Source revision and tag labels are applied during chunking, outside the BST graph.

## Deployment prerequisites

| Setting | Purpose |
| --- | --- |
| `CASD_CLIENT_CERT` variable and `CASD_CLIENT_KEY` secret | Existing Bluefin mTLS identity. Both are required on consumers even when the builder has a local socket. |
| `COSMIC_REMOTE_JOBS` variable | Optional compiler jobs per builder. Defaults to Dakota's 16 with two builders; size for the actual execution host. |
| `COSMIC_BUILD_RUNNER`, `COSMIC_SIGN_RUNNER` variables | Optional single runner labels for build/test and export/signing pools. Empty selects GitHub-hosted Ubuntu 24.04. Never assign long-lived machines: use disposable VMs with Podman 5+, skopeo, native overlay, passwordless runner sudo and enough scratch capacity. Build/test runners require KVM. Only build-pool infrastructure may expose the writable CAS socket. |
| GHCR access | Grant the canonical repository Actions write access to all four packages and package administration for PR version cleanup. Keep the existing `Build OK` rule and `build` label. |
| `R2_BUCKET`, `ISO_PUBLIC_URL` variables | Dedicated COSMIC bucket and HTTPS public root. Do not point these at Dakota's bucket. |
| `R2_ACCESS_KEY`, `R2_SECRET_KEY`, `R2_ENDPOINT` secrets | Bucket-scoped credentials and HTTPS endpoint for list, write, rotation and deletion. Leave all five storage settings unset to use seven-day Actions downloads. Partial configuration fails rather than advertising a broken link. |
| `nightly`, `testing`, `stable` environments | Restrict to `main`, require a reviewer for `stable` before enabling stable promotion or rollback. Repository settings are not provisioned by the workflows. |
| `GH_TRACK_TOKEN` secret | Allows the existing source tracker to open PRs that receive validation. Tracking PRs do not implicitly receive `build`. |

## Previews and media

The packages are `cosmic`, `cosmic-nvidia`, `cosmic-gaming` and `cosmic-nvidia-gaming` under `ghcr.io/razorfinos-org`. For example, `sudo bootc switch ghcr.io/razorfinos-org/cosmic:pr-70` selects the standard preview. Reboot after a switch. Switch the same repository back to `:nightly` before the PR closes. Preview tags are mutable and are not signed release candidates.

`pr_test.py` rejects a stale OCI revision, installs the pinned GHCR image with bootc into a fresh loopback disk file and boots it under QEMU. COSMIC tests all four previews rather than just Dakota's standard pair. The direct NVIDIA disk test uses guest-only masks for GPU services because the VM has virtio graphics. This does not test physical NVIDIA hardware. The direct-disk installer temporarily unloads Ubuntu's `lsblk` AppArmor profile if present and restores it at the end of the install. Runner provisioning and loopback installation are CI-only. KVM access is checked at each QEMU launch, not just before the first USB boot.

Changes to the live installer, initramfs, ISO tooling or boot tests also produce media from that exact digest. `iso_changed()` is the path list. CI checks the embedded digest, update tag and ESP size; boots the media both ways; migrates the running system during Initial Setup; and independently boots the migrated disk. Standard Mesa also tests passphrase and emulated TPM unlock. Only passing variants appear in the bot's per-PR comment. Actions downloads require a GitHub login. The direct R2 objects are `<image>-pr-N.iso`, `.iso.json` and `.iso-CHECKSUM`. Keep the ISO and receipt together when checking the checksum list.

## Publication, promotion and recovery

1. `publish.yml` accepts a successful canonical `build.yml` push or dispatch for the exact current `main` SHA. To retry publication without recompiling, dispatch `publish.yml` on `main` with that successful **build** run ID. It reads CAS, not workflow artifacts from the triggering run. Superseded main builds cannot move the channel.
2. Export restores ownership, chunks and lints both images per kernel. The temporary candidate tag is `sha-<commit>-<publish-run>-<attempt>`. Cosign signatures and GitHub provenance are bound to the pushed manifest digests. BuildStream-native SPDX attachments run separately from promotion. Candidate verification requires the `publish.yml` main identity and source SHA. Existing tags also accept the former `build.yml` main signer so the first migration can verify the preceding channel.
3. `iso.yml` consumes the same publish run's two NVIDIA receipts. It exercises both kernel families and all three install modes, signing the ISO and receipt checksum list only after the VM tests. `promote.yml` checks the four receipts and current main SHA before advancing `nightly`. No PR or manual ISO run can supply a channel receipt.
4. For `testing`, dispatch `promote.yml` with the successful **publish** run ID. For `stable`, use a successful **testing promotion** run ID. For `rollback`, select the earlier successful **stable promotion** run whose four digests should be restored. These operations use the retained `channel-receipt`, not mutable source tags. The retention request is 90 days, subject to repository limits. Bootstrap is only for an entirely absent destination, never rollback. GHCR has no multi-package transaction; after an interruption inspect `channel.json` and all four tags before retrying.
5. Daily media uses the two published NVIDIA variants with the installer's non-NVIDIA fallback. R2 stores three backup generations per family and channel, including signed checksum bundles. `skip_upload` or a direct manual `iso.yml` run keeps media in Actions. Container and checksum signatures are not UEFI signing: unlike Dakota, COSMIC has no provisioned Secure Boot signing chain. The workflow never imports Dakota's private keys or claims these previews are Secure Boot signed.
