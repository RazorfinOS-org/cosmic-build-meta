"""Tests for the parts of the live installer that decide what gets erased or
removed (files/live-iso/installer/), and for the checks around the ISO build.

None of them needs D-Bus, a disk, QEMU or root.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(path: str):
    """Import a file that is not on the module path (or is not named like a module)."""
    name = Path(path).stem.replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    # No __pycache__ next to the sources: BuildStream imports those
    # directories whole, so a stray file there changes what gets built.
    writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writes
    return module


disks = load("files/live-iso/installer/disks.py")
origin = load("files/live-iso/installer/origin.py")
cleanup = load("files/live-iso/installer/cleanup.py")


class FakePolicy:
    """libpwquality as strength.py uses it: short passphrases are refused,
    longer ones score 10 points a character."""

    class PWQError(Exception):
        pass

    class PWQSettings:
        def read_config(self) -> None:
            pass

        def check(self, password: str) -> int:
            if len(password) < 8:
                raise FakePolicy.PWQError(-6, "The password is shorter than 8 characters")
            return min(10 * len(password), 100)


sys.modules["pwquality"] = FakePolicy
strength = load("files/live-iso/installer/strength.py")
del sys.modules["pwquality"]
check_seed = load("files/live-iso/check-seed.py")
smoke = load("scripts/iso_smoke_boot.py")
install_guest = load("scripts/iso_install_guest.py")
install_test = load("scripts/iso_install_test.py")

GB = 1024**3
DATA = ROOT / "scripts/testdata/live-installer"


def disk(name: str, **fields) -> dict:
    return {"name": name, "type": "disk", "size": 500 * GB, "ro": False, "model": "Example SSD",
            "serial": f"serial-{name}", "wwn": None, "tran": "nvme", "pttype": None, "fstype": None, **fields}


def offer(tree: list[dict], in_use: set[str] = frozenset(), skip: set[str] = frozenset()) -> list:
    """describe() with every disk of the tree partitionable, except `skip`."""
    partitionable = {d["name"]: n for n, d in enumerate(tree, 1) if d["name"] not in skip}
    return disks.describe(tree, set(in_use), partitionable)


class Recorded(unittest.TestCase):
    """What lsblk and systemd-repart print in a live session (systemd 262,
    util-linux 2.41) for disks in known states: the files in testdata.

    sda, sdb and vda are blank, vda without a serial number. sdc has an
    empty GPT, sdd an empty MBR, sde a GPT with one unformatted partition,
    sdf ext4 on the whole disk. sdg is 4 GiB. sdh is the install media,
    read-only, with the live filesystem's second device on zram0.
    """

    def setUp(self) -> None:
        tree = json.loads((DATA / "lsblk.json").read_text())["blockdevices"]
        self.partitionable = disks.parse_candidates((DATA / "candidates.jsonseq").read_text())
        self.disks = {d.name: d for d in disks.describe(tree, {"sdh2", "zram0"}, self.partitionable)}

    def test_candidates(self) -> None:
        self.assertEqual(set(self.partitionable), {"sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg", "vda"})
        self.assertEqual(self.partitionable["vda"], 9)

    def test_the_install_media_and_its_memory_device_are_left_out(self) -> None:
        self.assertEqual(sorted(self.disks), ["sda", "sdb", "sdc", "sdd", "sde", "sdf", "sdg", "vda"])

    def test_a_disk_without_partitions_is_empty_whatever_its_table(self) -> None:
        empty = {name for name, d in self.disks.items() if not d.has_data}
        self.assertEqual(empty, {"sda", "sdb", "sdc", "sdd", "sdg", "vda"})

    def test_a_partition_or_a_bare_filesystem_is_data(self) -> None:
        self.assertTrue(self.disks["sde"].has_data)
        self.assertTrue(self.disks["sdf"].has_data)

    def test_only_the_small_disk_has_a_problem(self) -> None:
        self.assertEqual({name: d.problem for name, d in self.disks.items() if d.problem},
                         {"sdg": "This disk is too small. COSMIC needs at least 10 GB."})

    def test_a_disk_without_a_serial_number_still_has_an_identity(self) -> None:
        self.assertEqual(self.disks["vda"].ident, "9|||21474836480")
        self.assertEqual(self.disks["sda"].ident, "10|QM00001|QEMU HARDDISK|42949672960")


class Describe(unittest.TestCase):
    def names(self, tree: list[dict], in_use: set[str] = frozenset(), skip: set[str] = frozenset()) -> list[str]:
        return [d.name for d in offer(tree, in_use, skip)]

    def test_whole_disks_are_offered(self) -> None:
        self.assertEqual(self.names([disk("nvme0n1"), disk("sda")]), ["nvme0n1", "sda"])

    def test_install_media_is_left_out(self) -> None:
        stick = disk("sdb", children=[{"name": "sdb1"}, {"name": "sdb2"}])
        self.assertEqual(self.names([disk("sda"), stick], {"sdb2", "zram0"}), ["sda"])

    def test_installed_disk_is_left_out_through_its_mapping(self) -> None:
        installed = disk("sda", children=[{"name": "sda1"}, {"name": "sda2", "children": [{"name": "root"}]}])
        self.assertEqual(self.names([installed], {"root", "dm-0"}), [])

    def test_everything_that_is_not_a_disk_is_left_out(self) -> None:
        tree = [disk("sr0", type="rom"), disk("loop0", type="loop"), disk("sda")]
        self.assertEqual(self.names(tree), ["sda"])

    def test_what_systemd_repart_cannot_partition_is_left_out(self) -> None:
        boot_area = disk("mmcblk0boot0", size=4 * 1024**2, ro=True)
        tree = [disk("zram0"), disk("dm-0", size=8 * GB), boot_area, disk("sda")]
        self.assertEqual(self.names(tree, skip={"zram0", "dm-0", "mmcblk0boot0"}), ["sda"])

    def test_a_drive_with_nothing_in_it_is_left_out(self) -> None:
        self.assertEqual(self.names([disk("sdb", size=0), disk("sdc", size=None), disk("sda")]), ["sda"])

    def test_small_and_read_only_disks_are_shown_and_cannot_be_chosen(self) -> None:
        small, locked = offer([disk("sda", size=8 * GB), disk("sdb", ro=True)], skip={"sdb"})
        self.assertIn("too small", small.problem)
        self.assertIn("read-only", locked.problem)

    def test_the_size_limit_is_the_one_the_message_names(self) -> None:
        sold_as_10_gb, below = offer([disk("sda", size=10 * 1000**3), disk("sdb", size=10 * 1000**3 - 1)])
        self.assertEqual(sold_as_10_gb.problem, "")
        self.assertIn("at least 10 GB", below.problem)

    def test_old_lsblk_booleans(self) -> None:
        self.assertEqual(offer([disk("sda", ro="0")])[0].problem, "")
        self.assertIn("read-only", offer([disk("sda", ro="1")])[0].problem)

    def test_partitions_and_filesystems_count_as_data(self) -> None:
        cases = {"blank": disk("sda"), "empty table": disk("sda", pttype="gpt"),
                 "bare filesystem": disk("sda", fstype="crypto_LUKS"),
                 "partitions": disk("sda", pttype="gpt", children=[{"name": "sda1"}])}
        found = {label: offer([tree])[0].has_data for label, tree in cases.items()}
        self.assertEqual(found, {"blank": False, "empty table": False, "bare filesystem": True, "partitions": True})


class Candidates(unittest.TestCase):
    def test_records_are_split_on_the_separator_or_on_lines(self) -> None:
        one = '{"node":"/dev/nvme0n1","diskseq":3,"sizeBytes":1}'
        two = '{"node":"/dev/sda","diskseq":7}'
        expected = {"nvme0n1": 3, "sda": 7}
        self.assertEqual(disks.parse_candidates(f"\x1e{one}\n\x1e{two}\n"), expected)
        self.assertEqual(disks.parse_candidates(f"{one}\n{two}\n"), expected)
        self.assertEqual(disks.parse_candidates(""), {})


class Choose(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = [disk("sda"), disk("sdb", size=8 * GB)]
        self.offered = offer(self.tree)

    def test_the_confirmed_disk_is_returned(self) -> None:
        self.assertEqual(disks.choose(self.offered, "sda", self.offered[0].ident).name, "sda")

    def test_another_disk_under_the_same_name_is_refused(self) -> None:
        with self.assertRaisesRegex(disks.Refused, "changed"):
            disks.choose(offer([disk("sda", serial="another")]), "sda", self.offered[0].ident)

    def test_an_identical_disk_attached_later_is_refused(self) -> None:
        later = disks.describe([disk("sda")], set(), {"sda": 99})
        self.assertNotEqual(later[0].ident, self.offered[0].ident)
        with self.assertRaisesRegex(disks.Refused, "changed"):
            disks.choose(later, "sda", self.offered[0].ident)

    def test_a_name_that_is_not_offered_is_refused(self) -> None:
        for name in ("sda1", "zram0", "../sda", ""):
            with self.assertRaises(disks.Refused):
                disks.choose(self.offered, name, self.offered[0].ident)

    def test_a_disk_with_a_problem_is_refused(self) -> None:
        with self.assertRaisesRegex(disks.Refused, "too small"):
            disks.choose(self.offered, "sdb", self.offered[1].ident)


class RootPartition(unittest.TestCase):
    def test_encrypted_root_opens_with_the_key_file_and_the_tpm(self) -> None:
        self.assertIn("Encrypt=key-file+tpm2\n", disks.root_partition(True))

    def test_a_passphrase_disk_is_not_tied_to_the_tpm(self) -> None:
        typed = disks.root_partition(True, tpm=False)
        self.assertIn("Encrypt=key-file\n", typed)
        self.assertNotIn("tpm2", typed)
        self.assertEqual(disks.root_partition(False, tpm=False), disks.root_partition(False))

    def test_unencrypted_root_differs_only_in_the_encryption(self) -> None:
        plain = disks.root_partition(False)
        self.assertNotIn("Encrypt", plain)
        self.assertEqual(plain + "Encrypt=key-file+tpm2\n", disks.root_partition(True))
        self.assertIn("Type=root\n", plain)


class Release(unittest.TestCase):
    """Taking a used disk out of use before it is erased. The tree is what
    lsblk printed for a disk with a mounted filesystem, a RAID array, LVM on
    LUKS with swap on, and plain LVM."""
    GROUPS = {"/dev/mapper/oldcrypt": "cryptvg", "/dev/sda5": "oldvg"}

    def tree(self) -> dict:
        return json.loads((DATA / "lsblk-used-disk.json").read_text())["blockdevices"][0]

    def test_everything_comes_off_from_the_top_down(self) -> None:
        self.assertEqual(disks.release_steps(self.tree(), self.GROUPS), [
            ["umount", "/run/dirty/plain"],
            ["umount", "/run/dirty/raid"],
            ["umount", "/run/dirty/lv"],
            ["mdadm", "--stop", "/dev/md127"],
            ["swapoff", "/dev/mapper/cryptvg-swap"],
            ["vgchange", "--activate", "n", "cryptvg"],
            ["cryptsetup", "close", "oldcrypt"],
            ["vgchange", "--activate", "n", "oldvg"],
        ])

    def test_a_partition_mounted_inside_another_comes_off_first(self) -> None:
        nested = {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": None, "mountpoints": [], "children": [
            {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "ext4", "mountpoints": ["/mnt"]},
            {"name": "sda2", "path": "/dev/sda2", "type": "part", "fstype": "ext4", "mountpoints": ["/mnt/home"]},
            {"name": "sda3", "path": "/dev/sda3", "type": "part", "fstype": "ext4", "mountpoints": ["/mnt/home/photos/"]}]}
        self.assertEqual(disks.release_steps(nested, {}),
                         [["umount", "/mnt/home/photos/"], ["umount", "/mnt/home"], ["umount", "/mnt"]])

    def test_filesystems_come_off_before_any_device(self) -> None:
        tools = [step[0] for step in disks.release_steps(self.tree(), self.GROUPS)]
        self.assertEqual(tools[:3], ["umount"] * 3)
        self.assertNotIn("umount", tools[3:])

    def test_an_array_is_stopped_once_though_each_member_lists_it(self) -> None:
        steps = disks.release_steps(self.tree(), self.GROUPS)
        self.assertEqual(steps.count(["mdadm", "--stop", "/dev/md127"]), 1)

    def test_releasing_erases_nothing(self) -> None:
        tools = {step[0] for step in disks.release_steps(self.tree(), self.GROUPS)}
        self.assertEqual(tools, {"umount", "swapoff", "mdadm", "vgchange", "cryptsetup"})

    def test_a_physical_volume_without_a_group_is_left_alone(self) -> None:
        steps = disks.release_steps(self.tree(), {})
        self.assertNotIn("vgchange", [step[0] for step in steps])

    def test_a_blank_disk_needs_nothing(self) -> None:
        blank = {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": None, "mountpoints": []}
        self.assertEqual(disks.release_steps(blank, {}), [])
        self.assertEqual(disks.stacked(blank), [])
        self.assertEqual(disks.partitions(blank), [])

    def test_what_is_stacked_on_the_disk_is_named(self) -> None:
        self.assertEqual(disks.stacked(self.tree()), [
            "/dev/md127", "/dev/mapper/oldcrypt", "/dev/mapper/cryptvg-root",
            "/dev/mapper/cryptvg-swap", "/dev/mapper/oldvg-data"])

    def test_a_volume_group_on_the_whole_disk_counts_as_stacked(self) -> None:
        whole = {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": "LVM2_member", "mountpoints": [],
                 "children": [{"name": "vg-lv", "path": "/dev/mapper/vg-lv", "type": "lvm", "fstype": "ext4",
                               "mountpoints": []}]}
        self.assertEqual(disks.stacked(whole), ["/dev/mapper/vg-lv"])
        self.assertEqual(disks.release_steps(whole, {"/dev/sda": "vg"}), [["vgchange", "--activate", "n", "vg"]])

    def test_every_partition_is_wiped(self) -> None:
        self.assertEqual(disks.partitions(self.tree()), [f"/dev/sda{n}" for n in range(1, 6)])

    def test_the_tree_is_asked_for_as_a_tree(self) -> None:
        # Without NAME lsblk prints a flat list, and nothing below a
        # partition would be found.
        self.assertIn("NAME", disks.RELEASE_COLUMNS.split(","))

    def test_volume_groups_are_read_from_pvs(self) -> None:
        output = "  /dev/mapper/oldcrypt cryptvg\n  /dev/sda5            oldvg  \n  /dev/sdb1            \n"
        self.assertEqual(disks.parse_groups(output), self.GROUPS)

    def test_nothing_is_erased_before_the_disk_is_free(self) -> None:
        daemon = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        body = daemon[daemon.index("def release_disk("):daemon.index("def secret_file(")]
        self.assertLess(body.index("disks.stacked("), body.index("'wipefs'"))


class EndUsers(unittest.TestCase):
    """A program that still has a file open on the disk is ended, once the
    user has confirmed the erase. What must never happen is that a program
    using the live session's own filesystem is taken for one."""
    DISK = {"name": "sda", "path": "/dev/sda", "maj:min": "8:0", "type": "disk", "children": [
        {"name": "sda1", "path": "/dev/sda1", "maj:min": "8:1", "type": "part", "children": [
            {"name": "vg-lv", "path": "/dev/mapper/vg-lv", "maj:min": "252:3", "type": "lvm"}]}]}
    MOUNTINFO = ("30 1 0:27 / / rw - btrfs /dev/zram0 rw\n"
                 "41 30 0:25 / /run rw - tmpfs tmpfs rw\n"
                 "90 30 8:1 / /run/media/live/old rw - ext4 /dev/sda1 rw\n"
                 "91 30 0:55 / /run/media/live/data rw - btrfs /dev/mapper/vg-lv rw\n")
    NUMBERS = {"/dev/zram0": os.makedev(251, 0), "/dev/sda1": os.makedev(8, 1),
               "/dev/mapper/vg-lv": os.makedev(252, 3)}

    def test_the_disk_and_everything_on_it_has_a_number(self) -> None:
        self.assertEqual(disks.device_numbers(self.DISK),
                         {os.makedev(8, 0), os.makedev(8, 1), os.makedev(252, 3)})

    def test_only_filesystems_mounted_from_the_disk_count(self) -> None:
        found = disks.filesystems_on(disks.device_numbers(self.DISK), self.MOUNTINFO, self.NUMBERS.__getitem__)
        # ext4 has its partition's number, btrfs one of its own. The live
        # root (0:27) and /run (0:25) are not among them.
        self.assertEqual(found, {os.makedev(8, 1), os.makedev(0, 55)})

    def test_a_disk_with_nothing_mounted_names_no_filesystem(self) -> None:
        mounted = "30 1 0:27 / / rw - btrfs /dev/zram0 rw\n41 30 0:25 / /run rw - tmpfs tmpfs rw\n"
        self.assertEqual(disks.filesystems_on(disks.device_numbers(self.DISK), mounted, self.NUMBERS.__getitem__), set())

    def proc(self, tmp: str, processes: dict[int, dict[str, str]]) -> str:
        for pid, links in processes.items():
            base = Path(tmp, str(pid))
            (base / "fd").mkdir(parents=True)
            (base / "comm").write_text(links.pop("comm") + "\n")
            for name, target in links.items():
                (base / name).symlink_to(target)
        Path(tmp, "self").mkdir()
        return tmp

    def status(self, on_disk: set[str], devices: set[str]):
        def stat_of(path: str) -> types.SimpleNamespace:
            target = os.readlink(path)
            return types.SimpleNamespace(
                st_mode=0o060000 if target in devices else 0o100000,
                st_dev=2049 if target in on_disk else 27,
                st_rdev=os.makedev(252, 3) if target in devices else 0)
        return stat_of

    def test_what_uses_the_disk_is_found_and_nothing_else(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.proc(tmp, {
                1: {"comm": "systemd", "cwd": "/old"},
                200: {"comm": "bash", "cwd": "/old/photos", "exe": "/usr/bin/bash"},
                201: {"comm": "papers", "cwd": "/home/live", "fd/7": "/old/manual.pdf"},
                202: {"comm": "dd", "cwd": "/home/live", "fd/3": "/dev/mapper/vg-lv"},
                203: {"comm": "gnome-shell", "cwd": "/home/live", "fd/5": "/usr/lib/libfoo.so"},
                204: {"comm": "daemon", "cwd": "/old"},
            })
            status = self.status({"/old", "/old/photos", "/old/manual.pdf"}, {"/dev/mapper/vg-lv"})
            found = disks.users({2049}, {os.makedev(252, 3)}, proc, status, spare=frozenset({204}))
        self.assertEqual(found, {200: "bash", 201: "papers", 202: "dd"})

    def test_a_program_is_only_ended_after_a_polite_try(self) -> None:
        daemon = (ROOT / "files/live-iso/installer/daemon.py").read_text()
        body = daemon[daemon.index("def release_disk("):daemon.index("def secret_file(")]
        self.assertLess(body.index("run(*step)"), body.index("end_users(disk)"))
        ending = daemon[daemon.index("def end_users("):daemon.index("def release_disk(")]
        self.assertLess(ending.index("signal.SIGTERM"), ending.index("signal.SIGKILL"))
        self.assertIn("/proc/self/mountinfo", ending)


class Unlock(unittest.TestCase):
    """How an encrypted disk opens at startup: by itself, or with a
    passphrase the user chose in the installer."""
    INSTALLER = ROOT / "files/live-iso/installer"

    def daemon(self) -> str:
        return (self.INSTALLER / "daemon.py").read_text()

    def test_the_policy_refuses_a_weak_passphrase(self) -> None:
        self.assertEqual(strength.level(""), (0, ""))
        self.assertEqual(strength.level("short"), (strength.REFUSED, "The password is shorter than 8 characters"))
        self.assertEqual(strength.refusal("short"), "The password is shorter than 8 characters")
        self.assertEqual(strength.refusal(""), "The passphrase is empty.")

    def test_an_allowed_passphrase_gets_a_level(self) -> None:
        self.assertEqual(strength.level("eightchr"), (4, ""))
        self.assertEqual(strength.level("a much longer one"), (strength.TOP, ""))
        self.assertEqual(strength.refusal("eightchr"), "")

    def test_the_passphrase_is_never_kept(self) -> None:
        daemon = self.daemon()
        saved = daemon[daemon.index("def _save("):daemon.index("def _restore(")]
        self.assertNotIn("passphrase", saved)
        self.assertNotIn("passphrase}", daemon.replace("with a passphrase", ""))
        added = daemon[daemon.index("def _add_passphrase("):daemon.index("def _move(")]
        self.assertIn("os.unlink(passfile)", added)
        self.assertIn("self._passphrase = ''", added)

class Cleanup(unittest.TestCase):
    def test_only_plain_paths_below_etc_and_var_are_removed(self) -> None:
        allowed = ["/etc/xdg/autostart/org.razorfinos-org.Installer.desktop", "/var/home/live"]
        refused = ["/usr/bin/bash", "/etc/../usr/bin/bash", "/var/opt/../../usr", "etc/passwd", "/etc", "/etc//x", ""]
        self.assertEqual([p for p in allowed + refused if cleanup.removable(p)], allowed)


class CheckSeed(unittest.TestCase):
    SUPER = "label\t\t\tcosmic-live\ntotal_bytes\t\t5181014016\nbytes_used\t\t4830248960\nnodesize\t\t16384\n"

    def test_superblock_fields(self) -> None:
        self.assertEqual(check_seed.superblock(self.SUPER),
                         {"total_bytes": 5181014016, "bytes_used": 4830248960, "nodesize": 16384})

    def test_a_tight_image_passes(self) -> None:
        self.assertEqual(check_seed.unused_problem(check_seed.superblock(self.SUPER)), "")

    def test_a_stray_chunk_fails(self) -> None:
        fields = {"total_bytes": 4830248960 + 335 * 1024**2 + 2 * GB, "bytes_used": 4830248960}
        self.assertIn("nothing uses", check_seed.unused_problem(fields))


class Origin(unittest.TestCase):
    SAMPLE_ORIGIN = (
        "[origin]\n"
        "container-image-reference = ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic-nvidia:testing\n"
        "\n[boot]\n"
        "boot_type = bls\n"
        "digest = deadbeef\n"
        "\n[image]\n"
        "manifest_digest = sha256:0123456789abcdef\n"
    )

    def _add_pci(self, pci_root: Path, addr: str, class_code: str, vendor: str) -> None:
        dev = pci_root / addr
        dev.mkdir(parents=True)
        (dev / "class").write_text(class_code + "\n")
        (dev / "vendor").write_text(vendor + "\n")

    def test_detects_nvidia_display_classes(self) -> None:
        for class_code in ("0x030000", "0x030200", "0x038000"):
            with tempfile.TemporaryDirectory() as tmp:
                pci = Path(tmp)
                self._add_pci(pci, "0000:01:00.0", class_code, "0x10de")
                self.assertTrue(origin.has_nvidia_gpu(pci), class_code)

    def test_detects_nvidia_in_hybrid_gpu_and_uppercase_hex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x8086")
            self._add_pci(pci, "0000:01:00.0", "0x030200", "0x10DE")
            self.assertTrue(origin.has_nvidia_gpu(pci))

    def test_ignores_non_display_nvidia_and_other_gpus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pci = Path(tmp)
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x8086")  # Intel VGA
            self._add_pci(pci, "0000:00:03.0", "0x030000", "0x1002")  # AMD VGA
            self._add_pci(pci, "0000:01:00.1", "0x040300", "0x10de")  # NVIDIA HDMI audio
            self.assertFalse(origin.has_nvidia_gpu(pci))

    def test_live_masks_only_without_display_gpu_and_on_live_boot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            units, pci = Path(tmp) / 'generator', Path(tmp) / 'pci'
            units.mkdir()
            self._add_pci(pci, '00:02.0', '0x030000', '0x8086')
            origin.live_masks(units, 'root=LABEL=cosmic-live quiet', pci)
            self.assertFalse(list(units.iterdir()))
            origin.live_masks(units, 'ro cosmic.live quiet', pci)
            self.assertEqual({u.name for u in units.iterdir()}, set(origin.NVIDIA_UNITS))
            for link in units.iterdir():
                self.assertEqual(link.readlink(), Path('/dev/null'))
                link.unlink()
            self._add_pci(pci, '01:00.0', '0x030200', '0x10de')
            origin.live_masks(units, 'ro cosmic.live quiet', pci)
            self.assertFalse(list(units.iterdir()))

    def test_missing_sysfs_returns_false(self) -> None:
        self.assertFalse(origin.has_nvidia_gpu(Path("/nonexistent/pci/devices")))

    def test_non_nvidia_reference_rewrites_only_repo_name(self) -> None:
        cases = {
            "ghcr.io/razorfinos-org/cosmic-nvidia:testing":
                "ghcr.io/razorfinos-org/cosmic:testing",
            "ghcr.io/razorfinos-org/cosmic-nvidia:stable":
                "ghcr.io/razorfinos-org/cosmic:stable",
            "ghcr.io/razorfinos-org/cosmic-nvidia-gaming:testing":
                "ghcr.io/razorfinos-org/cosmic-gaming:testing",
            "ghcr.io/razorfinos-org/cosmic-nvidia-open:stable":
                "ghcr.io/razorfinos-org/cosmic:stable",
            "ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic-nvidia:testing":
                "ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic:testing",
            "localhost:5000/cosmic-nvidia:pr-12":
                "localhost:5000/cosmic:pr-12",
            # Already non-NVIDIA or -nvidia outside repo name: unchanged.
            "ghcr.io/razorfinos-org/cosmic:testing":
                "ghcr.io/razorfinos-org/cosmic:testing",
            "ghcr.io/razorfinos-org/cosmic:test-nvidia":
                "ghcr.io/razorfinos-org/cosmic:test-nvidia",
            "ghcr.io/my-nvidia-org/cosmic:testing":
                "ghcr.io/my-nvidia-org/cosmic:testing",
        }
        for source, expected in cases.items():
            self.assertEqual(origin.non_nvidia_reference(source), expected, source)

    def test_configure_target_rewrites_origin_without_nvidia_gpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "pci"
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x1af4")  # virtio-gpu
            origin_path = root / "fs/state/deploy/abc123/abc123.origin"
            origin_path.parent.mkdir(parents=True)
            origin_path.write_text(self.SAMPLE_ORIGIN)
            origin_path.chmod(0o644)

            changes = origin.configure_target(root / "fs", pci_root=pci)
            self.assertEqual(changes, [(
                "ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic-nvidia:testing",
                "ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic:testing",
            )])
            rewritten = origin_path.read_text()
            self.assertIn("container-image-reference = ostree-unverified-image:docker://ghcr.io/razorfinos-org/cosmic:testing\n", rewritten)
            self.assertIn("digest = deadbeef\n", rewritten)
            self.assertIn("manifest_digest = sha256:0123456789abcdef\n", rewritten)
            self.assertEqual(origin_path.stat().st_mode & 0o777, 0o644)

    def test_configure_target_keeps_nvidia_origin_when_nvidia_gpu_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "pci"
            self._add_pci(pci, "0000:01:00.0", "0x030000", "0x10de")
            origin_path = root / "fs/state/deploy/abc123/abc123.origin"
            origin_path.parent.mkdir(parents=True)
            origin_path.write_text(self.SAMPLE_ORIGIN)

            self.assertEqual(origin.configure_target(root / "fs", pci_root=pci), [])
            self.assertEqual(origin_path.read_text(), self.SAMPLE_ORIGIN)

    def test_configure_target_noop_for_non_nvidia_iso(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pci = root / "pci"
            self._add_pci(pci, "0000:00:02.0", "0x030000", "0x8086")
            origin_path = root / "fs/state/deploy/abc123/abc123.origin"
            origin_path.parent.mkdir(parents=True)
            base_origin = self.SAMPLE_ORIGIN.replace("cosmic-nvidia:testing", "cosmic:testing")
            origin_path.write_text(base_origin)

            self.assertEqual(origin.configure_target(root / "fs", pci_root=pci), [])
            self.assertEqual(origin_path.read_text(), base_origin)

    def test_hold_nvidia_back_denies_the_modules_and_masks_the_units(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            origin.hold_nvidia_back(etc)
            denied = (etc / origin.DENYLIST).read_text().splitlines()
            for module in ("nvidia", "nvidia_modeset", "nvidia_drm", "nvidia_uvm"):
                self.assertIn(f"blacklist {module}", denied)
            units = etc / "systemd/system"
            for unit in origin.NVIDIA_UNITS:
                self.assertEqual((units / unit).readlink(), Path("/dev/null"), unit)

    def test_hold_nvidia_back_starts_the_update_only_on_an_nvidia_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            units = Path(tmp) / "etc/systemd/system"
            origin.hold_nvidia_back(Path(tmp) / "etc")
            timer = (units / origin.UPDATE_TIMER).read_text()
            self.assertIn("Unit=bootc-fetch-apply-updates.service\n", timer)
            self.assertIn(f"ConditionPathExists={origin.NVIDIA_IMAGE_MARKER}\n", timer)
            link = units / "timers.target.wants" / origin.UPDATE_TIMER
            self.assertEqual(link.resolve(), (units / origin.UPDATE_TIMER).resolve())

    def test_the_cleanup_removes_everything_that_was_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            origin.hold_nvidia_back(etc)
            written = sorted(
                str(path.relative_to(etc)) for path in etc.rglob("*")
                if path.is_symlink() or path.is_file())
            self.assertEqual(written, sorted(origin.held_back_paths()))
            units = etc / "systemd/system"
            unit = (units / origin.CLEANUP_UNIT).read_text()
            self.assertIn(f"ConditionPathExists=!{origin.NVIDIA_IMAGE_MARKER}\n", unit)
            command = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
            self.assertEqual(command.split()[:2], ["ExecStart=/usr/bin/rm", "-f"])
            self.assertEqual(sorted(command.split()[2:]), [f"/etc/{path}" for path in written])
            link = units / "multi-user.target.wants" / origin.CLEANUP_UNIT
            self.assertEqual(link.resolve(), (units / origin.CLEANUP_UNIT).resolve())

    def test_hold_nvidia_back_can_run_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            etc = Path(tmp) / "etc"
            origin.hold_nvidia_back(etc)
            origin.hold_nvidia_back(etc)
            self.assertEqual((etc / "systemd/system" / origin.NVIDIA_UNITS[0]).readlink(), Path("/dev/null"))


class SmokeBoot(unittest.TestCase):
    def test_guest_has_no_network(self) -> None:
        command = smoke.command(Path("x.iso"), "usb", "code.fd", Path("vars.fd"), Path("serial.log"))
        self.assertEqual(command[command.index("-nic") + 1], "none")

    def test_failed_units_are_read_from_the_console(self) -> None:
        console = f"noise\n{smoke.FAILED_UNITS}\nfoo.service loaded failed failed Foo\nbar.mount loaded failed\n{smoke.END}\n{smoke.PASSED}\n"
        self.assertEqual(smoke.failed_units(console), ["foo.service", "bar.mount"])
        self.assertEqual(smoke.failed_units(f"{smoke.FAILED_UNITS}\n{smoke.END}\n"), [])
        self.assertEqual(smoke.failed_units("no report"), [])
