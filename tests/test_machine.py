"""This computer as a test machine: keeping it awake with the lid closed
(xm-hold), the throwaway virtual machine (xm-vm) and the backup onto a USB
drive (xm-backup). QEMU, lsblk and logind are stubs; restic is the real one
where it is installed, on a folder in the sandbox."""
import json
import os
import pty
import select
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from test_hardware import Case
from xmtest import LOG_STUB, REPO, wait_for

# as the real one: runs the command after its options
INHIBIT = LOG_STUB + 'while [ "${1#--}" != "$1" ]; do shift; done\nexec "$@"\n'


class Hold(Case):
    real = ("xm-hold",)

    def setUp(self):
        super().setUp()
        self.sb.stub("systemd-inhibit", INHIBIT)
        self.sb.env["XM_PROC"] = str(self.sb.root / "proc")
        self.lid = self.sb.root / "proc/acpi/button/lid/LID/state"
        self.lid.parent.mkdir(parents=True)
        self.lid.write_text("state:      open\n")

    def test_it_runs_it_with_the_lid_held(self):
        r = self.sb.run("xm-hold", "a long test", "sh", "-c", "cat; exit 3", input="what came in")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (3, "what came in", ""))
        held = [c for c in self.sb.calls() if c.startswith("systemd-inhibit") and "--why=a long test" in c]
        self.assertEqual(len(held), 1)
        self.assertIn("--what=handle-lid-switch ", held[0], "Suspend in the menu is meant: that isn't held")

    def test_the_screen_locks_as_the_lid_closes(self):
        p = self.sb.popen("xm-hold", "a long test", "sleep", "4")
        self.addCleanup(p.wait)
        time.sleep(0.5)
        self.assertNotIn("xm-lock", self.log())
        self.lid.write_text("state:      closed\n")
        wait_for(lambda: "xm-lock now" in self.sb.calls(), 4, what="the lock")
        self.assertIn("Awake with the lid closed", self.log())
        self.assertEqual(p.wait(6), 0)
        self.assertEqual(self.sb.calls().count("xm-lock now"), 1)
        time.sleep(0.2)
        self.assertFalse([x for x in self.sb.left_running() if b"xm-hold" in Path(f"/proc/{x}/cmdline").read_bytes()], "its watcher stayed")

    def test_it_ends_with_the_job_that_asked_for_it(self):
        """A job that is killed: its end of the pipe goes, and the hold with it."""
        p = self.sb.popen("xm-hold", "a long test", "cat", stdin=subprocess.PIPE)
        time.sleep(0.4)
        self.assertIsNone(p.poll())
        p.stdin.close()
        self.assertEqual(p.wait(3), 0)

    def test_without_logind_or_a_lid(self):
        self.sb.stub("systemd-inhibit", LOG_STUB + "exit 1\n")
        self.assertEqual(self.sb.run("xm-hold", "x", "echo", "done").stdout, "done\n")
        self.sb.stub("systemd-inhibit", INHIBIT)
        shutil.rmtree(self.sb.root / "proc")
        self.assertEqual(self.sb.run("xm-hold", "x", "echo", "done").stdout, "done\n")


class Vm(Case):
    real = ("xm-vm",)
    QEMU = LOG_STUB + 'echo "TMPDIR=$TMPDIR" >>"$XM_TEST_LOG"\n[ -n "$XM_BAD" ] && { echo "qemu: first"; echo "qemu: no space"; exit 1; } >&2\nsleep ${XM_SLOW:-0}\n'

    def setUp(self):
        super().setUp()
        self.sb.stub("qemu-system-x86_64", self.QEMU)
        self.sb.stub("qemu-img", LOG_STUB + 'for a; do case $a in *.qcow2) : >"$a" ;; esac; done\n')
        self.sb.stub("xdotool", LOG_STUB + 'case $1 in search) echo 77 ;; esac\n')
        self.images = self.sb.home / ".local/share/xm-vm"
        self.free(12)

    def free(self, gb):
        self.sb.env["XM_PROC"] = str(self.sb.root / "proc")
        (self.sb.root / "proc").mkdir(exist_ok=True)
        (self.sb.root / "proc/meminfo").write_text(f"MemTotal: 99 kB\nMemAvailable:   {gb * 1024 * 1024} kB\n")

    def image(self, name="ubuntu"):
        """A link, to one that lies beside what it is built on."""
        real = self.sb.home / "vms" / f"{name}-disk.qcow2"
        real.parent.mkdir(exist_ok=True)
        real.touch()
        self.images.mkdir(parents=True, exist_ok=True)
        (self.images / f"{name}.qcow2").symlink_to(real)
        return real

    def vm(self, *args, code=0):
        r = self.sb.run("xm-vm", *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def started(self):
        return [c for c in self.sb.calls() if c.startswith("qemu-system")]

    def test_nothing_stays(self):
        disk = self.image()
        self.vm()
        call, = self.started()
        self.assertIn(" -snapshot ", call)
        self.assertIn(f"file={disk},if=virtio", call, "the link's own folder has nothing it is built on")
        self.assertIn("-m 4096 ", call)
        self.assertIn("TMPDIR=/var/tmp", self.sb.calls(), "/tmp is memory")
        self.assertIn("Throwaway ubuntu closed Nothing of it was kept", self.popups()[-1])

    def test_to_keep(self):
        self.image()
        self.vm("change", "ubuntu")
        call, = self.started()
        self.assertNotIn("-snapshot", call)
        self.assertIn("window-close=off", call, "closing its window would pull its plug")

    def test_the_key_again_goes_to_its_window(self):
        self.image()
        self.sb.env["XM_SLOW"] = "1.5"
        p = self.sb.popen("xm-vm")
        wait_for(self.started, what="it")
        self.vm()
        self.assertEqual(len(self.started()), 1)
        self.assertIn("xdotool windowactivate 77", self.sb.calls())
        self.assertEqual(p.wait(5), 0)

    def test_which_one(self):
        self.assertIn("No image for a virtual machine yet", self.vm(code=1))
        self.image()
        self.image("debian")
        self.sb.stub("xm-dmenu", LOG_STUB + "head -n 1\n")
        self.vm()
        self.assertIn("debian-disk", self.started()[0])
        self.sb.stub("xm-dmenu", LOG_STUB + "exit 1\n")       # Escape
        self.vm()
        self.assertEqual(len(self.started()), 1)
        self.assertIn("No image called arch", self.vm("arch", code=1))
        self.assertRegex(self.vm("list"), r"debian +/.*debian-disk.qcow2\nubuntu ")

    def test_memory(self):
        self.image()
        for gb, mb in ((6, "3072"), (3, "2048")):
            self.free(gb)
            self.vm()
            self.assertIn(f"-m {mb} ", self.started()[-1])
        self.free(2)
        self.assertIn("Not enough memory free", self.vm(code=1))
        self.assertEqual(len(self.started()), 2)

    def test_it_says_why_it_didnt_run(self):
        self.image()
        self.sb.env["XM_BAD"] = "1"
        self.vm(code=1)
        self.assertIn("ubuntu didn't run qemu: no space", self.popups()[-1])

    def test_a_new_one_never_over_another(self):
        iso = self.sb.home / "ubuntu.iso"
        iso.touch()
        self.vm("new", "fresh", iso)
        self.assertIn(f"-cdrom {iso}", self.started()[0])
        self.assertIn("There is an image called fresh already", self.vm("new", "fresh", iso, code=1))
        self.vm("new", "../x", iso, code=1)
        self.vm("new", "y", "/nonexistent.iso", code=1)
        self.assertEqual(len(self.started()), 1)


# restic where it isn't installed (GitLab's): says what the real one says
RESTIC = LOG_STUB + """case "$*" in
  *" init"*) mkdir -p "$2"; exit 0 ;;
  *" backup "*) [ -n "$XM_RC" ] && exit "$XM_RC"
    echo '{"message_type":"status","percent_done":0.5}'
    echo "{\\"message_type\\":\\"error\\",\\"error\\":{},\\"item\\":\\"$XM_ETC/shadow\\"}"
    [ -n "$XM_UNREAD" ] && echo "{\\"message_type\\":\\"error\\",\\"error\\":{},\\"item\\":\\"$XM_UNREAD\\"}"
    echo '{"message_type":"summary","data_added":2000000,"data_added_packed":1500000}'; exit 3 ;;
esac
"""


class Backup(Case):
    real = ("xm-backup",)

    def setUp(self):
        super().setUp()
        self.drive = self.sb.root / "media/Backup drive"
        self.drive.mkdir(parents=True)
        self.sb.env["XM_ETC"] = str(self.sb.root / "etc")
        (self.sb.root / "etc").mkdir()
        (self.sb.root / "etc/fstab").write_text("old\n")
        self.sb.stub("restic", RESTIC)
        self.sb.stub("xm-hold", LOG_STUB + 'shift; exec "$@"\n')
        self.plug()
        self.data, self.state = self.sb.home / ".local/share/xm-backup", self.sb.home / ".local/state/xm-backup"
        config = self.sb.home / ".config/xm-backup"
        config.mkdir(parents=True)
        (config / "folders").write_text("# c\n~/work\n")
        (config / "skip").write_text("# c\n~/work/big\nnode_modules\n")
        for name in ("work/a.txt", "work/big/huge", "work/x/node_modules/lib.js"):
            path = self.sb.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{name}\n")

    def plug(self, there=True):
        disk = {"name": "sda", "tran": "usb", "fstype": None, "model": "Stick", "children": [
            {"name": "sda1", "tran": None, "fstype": "ext4", "label": "Backup drive", "uuid": "1234-ABCD", "mountpoint": str(self.drive)}]}
        listed = json.dumps({"blockdevices": [{"name": "nvme0n1", "tran": "nvme", "fstype": "ext4", "uuid": "root", "mountpoint": "/"}] + [disk] * there})
        self.sb.stub("lsblk", LOG_STUB + f"cat <<'E'\n{listed}\nE\n")

    def backup(self, *args, code=0):
        r = self.sb.run("xm-backup", *args)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        return r.stdout + r.stderr

    def chosen(self):
        self.data.mkdir(parents=True)
        (self.data / "password").write_text("test\n")
        self.state.mkdir(parents=True)
        (self.state / "drive").write_text("1234-ABCD\n")
        (self.drive / "frostmonad-backup").mkdir()

    def setup(self, *answers):
        """xm-backup setup on a terminal: what it says; its exit code."""
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe(str(REPO / "xmonad/bin/xm-backup"), ["xm-backup", "setup"], self.sb.env)
        out, answers, end = "", list(answers), time.monotonic() + 20
        while time.monotonic() < end:
            if select.select([fd], [], [], 0.05)[0]:
                try:
                    out += os.read(fd, 4096).decode()
                except OSError:
                    break
            elif answers and out.rstrip(" ").endswith(("]", "assword:", "again:")):
                os.write(fd, (answers.pop(0) + "\n").encode())
                out += "\n"
        os.close(fd)
        return out, os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])

    def test_setting_it_up(self):
        out, code = self.setup("", "my word", "another")
        self.assertEqual(code, 1, out)
        self.assertIn("they weren't the same", out)
        self.assertFalse((self.state / "drive").exists())
        out, code = self.setup("", "my word", "my word")
        self.assertEqual(code, 0, out)
        self.assertIn("WRITE IT DOWN", out)
        self.assertNotIn("my word", out.replace("\r", ""))
        self.assertEqual((self.data / "password").stat().st_mode & 0o777, 0o600)
        self.assertFalse([c for c in self.sb.calls() if "my word" in c], "anybody here can read a command's words")
        wait_for(lambda: any("Backed up" in p for p in self.popups()), what="the first one")

    def test_off_unless_you_name_folders(self):
        self.chosen()
        (self.sb.home / ".config/xm-backup/folders").write_text("# a comment alone\n")
        for args in ((), ("run",), ("setup",)):
            self.assertIn("The backup is off: name folders in BACKUP", self.backup(*args, code=1))
        self.backup("plugged", "device_mounted", "1234-ABCD")
        time.sleep(0.4)
        self.assertFalse([c for c in self.sb.calls() if c.startswith(("restic", "xm-hold"))])
        self.assertFalse([line for line in (REPO / "config/xm-backup/folders").read_text().splitlines() if line[0] != "#"], "it comes switched on")

    def test_as_the_drive_comes(self):
        self.backup("plugged", "device_mounted", "1234-ABCD")      # never set up
        self.chosen()
        for event, uuid in (("device_added", "1234-ABCD"), ("device_mounted", "other"), ("device_mounted", ""), ("device_mounted", "None")):
            self.backup("plugged", event, uuid)
        time.sleep(0.4)
        self.assertFalse([c for c in self.sb.calls() if c.startswith("restic")])
        self.backup("plugged", "device_mounted", "1234-ABCD")
        wait_for(lambda: any("Backed up 1.5 MB new, under a minute" in p for p in self.popups()), what="the backup")
        call, = [c for c in self.sb.calls() if " backup " in c and c.startswith("restic")]
        self.assertTrue(call.endswith(f"{self.sb.home}/work {self.sb.root}/etc {self.state}/system"), call)
        skip = (self.state / "skip").read_text().splitlines()
        self.assertEqual(skip[:2], [f"{self.sb.home}/work/big", "node_modules"])
        self.assertIn(str(self.data), skip, "the password would go onto the drive")
        self.assertIn("-u low", self.popups()[-1], "/etc/shadow is root's: no news")
        self.sb.clear_calls()
        self.backup("plugged", "device_mounted", "1234-ABCD")      # again within the hour
        time.sleep(0.4)
        self.assertFalse([c for c in self.sb.calls() if c.startswith("restic")])

    def test_what_went_wrong_is_said(self):
        self.assertIn("xm-backup setup", self.backup(code=1))
        self.chosen()
        self.sb.env["XM_UNREAD"] = "/home/x/locked"
        self.backup()
        self.assertIn("1 file couldn't be read: /home/x/locked", self.log())
        for rc, why in (("12", "isn't the drive's"), ("10", "isn't on the drive any more"), ("1", "restic ended with 1")):
            self.sb.env["XM_RC"] = rc
            self.assertIn(why, self.backup(code=1))
            self.assertIn("Not backed up", self.log())
        (self.drive / "frostmonad-backup").rmdir()
        self.assertIn("pulled out", self.backup(code=1))
        self.plug(there=False)
        self.assertRegex(self.backup(code=1), r"isn't plugged in. The last one: today at \d\d:\d\d")

    @unittest.skipUnless(Path("/usr/bin/restic").exists(), "restic isn't installed")
    def test_with_the_real_restic(self):
        self.sb.unstub("restic")
        out, code = self.setup("1", "my word", "my word")
        self.assertEqual(code, 0, out)
        wait_for(lambda: any("Backed up" in p for p in self.popups()), 20, what="the first one")
        self.backup()
        restic = lambda *args: self.sb.run("/usr/bin/restic", "-r", self.drive / "frostmonad-backup", "--password-file", self.data / "password", *args, check=True).stdout
        self.assertEqual(len(json.loads(restic("snapshots", "--json"))), 2)
        saved = restic("ls", "latest")
        for there in (f"{self.sb.home}/work/a.txt", f"{self.sb.root}/etc/fstab", f"{self.state}/system/kernel.txt"):
            self.assertIn(f"{there}\n", saved)
        for not_there in ("huge", "lib.js", "password"):
            self.assertNotIn(not_there, saved)
        out, code = self.setup("1", "wrong")
        self.assertIn("that isn't its password", out)
        self.assertEqual((self.data / "password").read_text(), "my word\n", "the right one went")


class Ejecting(Case):
    real = ("xm-usb-menu",)

    def test_an_open_backup_is_closed_first(self):
        self.assertIn('run("xm-backup", "close")', (REPO / "xmonad/bin/xm-usb-menu").read_text())

    def test_what_udiskie_tells_the_backup(self):
        """install.sh's hook, only with BACKUP (test_scripts): it fills in the drive itself, with no shell between."""
        self.assertNotIn("xm-backup plugged", (REPO / "xmonad/xmonad.hs").read_text())
        self.assertIn("--event-hook 'xm-backup plugged {event} {id_uuid}'", (REPO / "install.sh").read_text())
        try:
            from udiskie.config import DeviceFilter
        except ImportError:
            self.skipTest("udiskie isn't installed")
        self.assertIn("id_uuid", DeviceFilter.VALID_PARAMETERS)


if __name__ == "__main__":
    unittest.main()
