"""This computer as a test machine: keeping it awake with the lid closed
(xm-hold) and the throwaway virtual machine (xm-vm). QEMU and logind are
stubs."""
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from test_hardware import Case
from xmtest import LOG_STUB, wait_for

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


if __name__ == "__main__":
    unittest.main()
