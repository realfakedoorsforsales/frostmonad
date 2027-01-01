"""xm-drivers, the drivers' and firmware's report, on a fake system (dpkg, apt,
fwupd, the journal and the rest stubbed, a fake / and /sys), and its panel
(Alt+Ctrl+D), the real one, on a report that never changes."""
import gzip
import json
import os
import time
import unittest

from PIL import ImageGrab

from test_hardware import Case
from xmtest import LOG_STUB, Xvfb, wait_for

DAY = 86400
OLD, NEW = "7.0.0-48-generic", "7.0.0-56-generic"
PACKAGES = {
    "linux-generic": "7.0.0-56.56", "libgl1-mesa-dri": "26.2.4-1ubuntu1", "mesa-vulkan-drivers": "26.2.4-1ubuntu1",
    "bluez": "5.85-4ubuntu0.4", "nvidia-driver-595-open": "595.112.13-0ubuntu1", "libnvidia-gl-595": "595.112.13-0ubuntu1",
    "linux-modules-nvidia-595-open-generic": "7.0.0-56.56", "amd64-microcode": "3.2025-1", "linux-firmware": "20260319.git21-1",
    "bash": "5.3-1",
}
BEST = {"nvidia-driver-620-open": "620.85.02-0ubuntu1", "linux-modules-nvidia-620-open-generic": "7.0.0-56.56"}


class System(Case):
    """A machine with an NVIDIA card where all is well; the tests spoil it."""
    real = ("xm-drivers",)

    def setUp(self):
        super().setUp()
        self.root = self.sb.root / "root"
        self.sb.env["XM_ROOT"] = str(self.root)
        self.now = time.time()
        self.installed, self.newer, self.staged, self.status = dict(PACKAGES), {}, set(), {}
        self.best = {}
        self.firmware = []
        for kernel in (OLD, NEW):
            self.put(f"boot/vmlinuz-{kernel}")
            self.put(f"boot/initrd.img-{kernel}")
            self.put(f"lib/modules/{kernel}/kernel/nvidia-595-open/nvidia.ko")
        self.put("proc/sys/kernel/osrelease", NEW)
        self.put("proc/cpuinfo", "vendor_id\t: AuthenticAMD\nmicrocode\t: 0xa500012\n")
        self.loaded("595.112.13")
        self.put("var/lib/apt/lists/partial/x")
        self.write("bus/pci/devices/0000:01:00.0/class", "0x030200")
        self.write("bus/pci/devices/0000:01:00.0/vendor", "0x10de")
        self.write("bus/pci/devices/0000:01:00.0/driver/x", "")
        self.write("class/dmi/id/bios_version", "UM535QE.302")
        self.write("class/dmi/id/bios_date", "10/26/2021")
        self.errors, self.cut, self.history = {}, set(), []
        self.usual = "i2c i2c-6: SMBus Timeout!"

    def put(self, rel, text=""):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def loaded(self, version):
        self.put("proc/driver/nvidia/version", f"NVRM version: NVIDIA UNIX Open Kernel Module for x86_64  {version}  Release Build\n")

    def begun(self, boot):
        """Ten sessions, one a day; the tenth is this one."""
        return self.now - (9 - boot) * DAY - 3600

    def lines(self, name, entries):
        path = self.sb.root / name
        path.write_text("".join(json.dumps({"MESSAGE": m, "_BOOT_ID": f"boot{b}", "__REALTIME_TIMESTAMP": str(int(t * 1e6))}) + "\n"
                                for b, t, m in entries))
        return path

    def make(self):
        """The programs' answers, as things are now."""
        out = lambda name, text: (self.sb.root / name, (self.sb.root / name).write_text(text))[0]
        rows = "".join(f"{self.status.get(p, 'ii ')}\t{p}\t{v}\n" for p, v in self.installed.items())
        self.sb.stub("dpkg-query", LOG_STUB + f"cat {out('dpkg', rows)}\n")
        policy = ""
        for p, v in {**self.installed, **self.best}.items():
            newest = self.newer.get(p, v)
            policy += (f"{p}:\n  Installed: {self.installed.get(p, '(none)')}\n  Candidate: {newest}\n  Version table:\n"
                       f"     {newest} 500{' (phased 10%)' if p in self.staged else ''}\n        500 http://archive x\n")
        self.sb.stub("apt-cache", LOG_STUB + f"cat {out('policy', policy)}\n")
        self.sb.stub("ubuntu-drivers", LOG_STUB + f"echo '{' '.join(self.best)}'\n")
        self.sb.stub("fwupdmgr", LOG_STUB + f"""case $1 in
  get-devices) cat {out('devices', json.dumps({"Devices": [{"Name": "TPM", "DeviceId": "t", "Version": "3.57", "Plugin": "tpm"}]}))} ;;
  get-updates) cat {out('updates', json.dumps({"Devices": self.firmware}))} ;;
esac\n""")
        starts = self.lines("starts", [(b, self.begun(b), f"Linux version {NEW} (buildd)") for b in range(10)])
        ends = self.lines("ends", [(b, self.begun(b) + 1000, "Sending SIGTERM to remaining processes...") for b in range(9) if b not in self.cut])
        said = sorted([(b, self.begun(b) + 5, self.usual) for b in range(10)]
                      + [(b, self.begun(b) + 9, m) for m, at in self.errors.items() for b in at], key=lambda e: e[1])
        errors = self.lines("errors", said)
        self.sb.stub("journalctl", LOG_STUB + f"""case "$*" in
  *"Linux version"*) cat {starts} ;;
  *systemd-shutdow*) cat {ends} ;;
  *"-p err"*|*"-p warning"*) cat {errors} ;;
esac\n""")
        self.put("var/log/apt/history.log", "\n\n".join(self.history) + "\n")

    def report(self, *args):
        self.make()
        self.sb.clear_calls()
        r = self.sb.run("xm-drivers", "--json", *args)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)

    def row(self, r, name):
        return next((v["installed"], v["newest"], v["state"]) for v in r["versions"] if v["name"] == name)

    def said(self, r, state):
        return [h["value"] for h in r["health"] if h["state"] == state]


class Versions(System):
    def test_all_well(self):
        r = self.report()
        self.assertEqual({v["state"] for v in r["versions"]}, {"ok", "info"}, r["versions"])
        self.assertEqual({h["state"] for h in r["health"]}, {"ok", "info"}, r["health"])
        self.assertEqual((r["waiting"], r["recommended"], r["firmware"]), ([], [], []))
        self.assertEqual(self.row(r, "Kernel"), ("7.0.0-56", "", "ok"))
        self.assertEqual(self.row(r, "BIOS"), ("302 (2021-10-26)", "", "info"))
        self.assertEqual(self.row(r, "CPU microcode"), ("0xa500012", "", "ok"))

    def test_it_only_looks(self):
        """No root, and nvidia-smi would keep the card awake."""
        self.report()
        self.assertFalse([c for c in self.sb.calls() if c.split(" ")[0] in ("sudo", "pkexec", "nvidia-smi", "apt-get", "apt")])

    def test_newer_ones_but_not_those_handed_out_in_stages(self):
        self.newer = {"libgl1-mesa-dri": "26.3.0-1ubuntu1", "bluez": "5.85-4ubuntu0.5", "linux-firmware": "20260901.git3-1", "bash": "6-1"}
        self.staged = {"linux-firmware"}
        r = self.report()
        self.assertEqual(self.row(r, "Graphics (Mesa)"), ("26.2.4", "26.3.0", "new"))
        self.assertEqual(self.row(r, "Bluetooth (BlueZ)"), ("5.85-4ubuntu0.4", "5.85-4ubuntu0.5", "new"))
        self.assertEqual(self.row(r, "Firmware files")[2], "ok")
        self.assertEqual(r["waiting"], ["bluez", "libgl1-mesa-dri"])
        self.sb.clear_calls()
        self.sb.run("xm-drivers", "update")
        self.assertEqual([c for c in self.sb.calls() if c.startswith("sudo")],
                         ["sudo apt-get install --only-upgrade bluez libgl1-mesa-dri"])

    def test_nothing_waits_nothing_is_installed(self):
        self.make()
        for command in ("update", "recommended"):
            self.assertEqual(self.sb.run("xm-drivers", command).returncode, 0)
        self.assertFalse([c for c in self.sb.calls() if c.startswith("sudo")])

    def test_the_recommended_driver(self):
        self.best = BEST
        quick = self.report("--quick")
        self.assertTrue(quick["pending"])
        self.assertFalse([c for c in self.sb.calls() if c.startswith("ubuntu-drivers")], "--quick waited for it")
        r = self.report()
        self.assertEqual(self.row(r, "NVIDIA"), ("595.112.13 (595-open)", "620.85.02 (620-open)", "best"))
        self.assertEqual(r["recommended"], list(BEST))
        again = self.report("--quick")
        self.assertFalse(again["pending"], "its answer isn't kept")
        self.assertEqual(again["recommended"], list(BEST))
        self.sb.clear_calls()
        said = self.sb.run("xm-drivers", "recommended").stdout
        self.assertEqual([c for c in self.sb.calls() if c.startswith("sudo")], [f"sudo apt-get install {' '.join(BEST)}"])
        self.assertIn("sudo apt-get install nvidia-driver-595-open linux-modules-nvidia-595-open-generic", said, "no way back")

    def test_what_waits_for_a_restart(self):
        self.loaded("595.91.07")
        self.put("proc/sys/kernel/osrelease", OLD)
        r = self.report()
        self.assertEqual(self.row(r, "NVIDIA"), ("595.91.07 runs", "595.112.13 (595-open)", "restart"))
        self.assertEqual(self.row(r, "Kernel"), ("7.0.0-48", "7.0.0-56", "restart"))

    def test_the_changelogs(self):
        """The newer one's from Ubuntu's server, down to the version you have; the
        recommended one's too; the rest from the packages' own notes."""
        def log(name, *versions):
            return "\n".join(f"{name} ({v}) resolute; urgency=medium\n\n  * Fix in {v} that goes\n    on here\n    - under it\n\n"
                             f" -- A <a@b>  Mon, 07 Dec 2026 14:22:29 +0100\n" for v in versions)
        for package, versions in (("bluez", ["5.85-4ubuntu0.4"]), (f"linux-modules-{NEW}", [f"7.0.0-{n}" for n in (56, 48, 44, 43)])):
            path = self.put(f"usr/share/doc/{package}/changelog.Debian.gz")
            path.write_bytes(gzip.compress(log(package, *versions).encode()))
        self.newer, self.best = {"bluez": "5.85-4ubuntu0.6"}, BEST
        self.report()
        served = self.sb.root / "served"
        served.write_text("Get:1 https://changelogs\n" + log("x", "5.85-4ubuntu0.6", "5.85-4ubuntu0.5", "5.85-4ubuntu0.4", "5.85-4ubuntu0.3"))
        self.sb.stub("apt-get", LOG_STUB + f"cat {served}\n")
        r = self.sb.run("xm-drivers", "--json", "changelog")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        notes = {(n["name"], n["state"]): n for n in json.loads(r.stdout)}
        self.assertEqual(set(notes), {("Bluetooth", "waits"), ("NVIDIA", "best"), ("Kernel", "installed")})
        waits = notes["Bluetooth", "waits"]
        self.assertEqual([e["version"] for e in waits["entries"]], ["5.85-4ubuntu0.6", "5.85-4ubuntu0.5"])
        self.assertEqual(waits["entries"][0], {"version": "5.85-4ubuntu0.6", "date": "7 Dec 2026", "items": [
            [False, "Fix in 5.85-4ubuntu0.6 that goes on here"], [True, "under it"]]})
        self.assertEqual(len(notes["Kernel", "installed"]["entries"]), 3, "all of its past")
        self.assertIn("5.85-4ubuntu0.6", self.sb.run("xm-drivers", "changelog").stdout)

    def test_a_long_changelog_is_cut(self):
        path = self.put(f"usr/share/doc/linux-modules-{NEW}/changelog.Debian.gz")
        path.write_bytes(gzip.compress(("linux (7) x; urgency=medium\n\n" + "  * a fix\n" * 600).encode()))
        self.make()
        (n,) = json.loads(self.sb.run("xm-drivers", "--json", "changelog").stdout)
        self.assertEqual((len(n["entries"][0]["items"]), n["more"]), (25, 575))

    def test_firmware(self):
        self.firmware = [{"Name": "TPM", "DeviceId": "t", "Releases": [{"Version": "3.60"}]}]
        r = self.report()
        self.assertEqual(self.row(r, "TPM"), ("3.57", "3.60", "new"))
        self.assertEqual(r["firmware"], ["TPM"])
        self.sb.run("xm-drivers", "firmware")
        self.assertIn("fwupdmgr update", self.sb.calls())

    def test_programs_that_fail_leave_their_part_out(self):
        self.make()
        for name in ("dpkg-query", "apt-cache", "fwupdmgr", "ubuntu-drivers", "journalctl"):
            self.sb.stub(name, "#!/bin/sh\nexit 1\n")
        r = self.sb.run("xm-drivers")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("Kernel", r.stdout)

    def test_not_a_command(self):
        for wrong in (["upgrade"], ["do"], ["do", "rm"], ["--json", "--fast"]):
            r = self.sb.run("xm-drivers", *wrong)
            self.assertEqual(r.returncode, 2, wrong)
            self.assertIn("xm-drivers look", r.stderr)


class Problems(System):
    def test_a_next_start_that_would_fail(self):
        (self.root / f"lib/modules/{NEW}/kernel/nvidia-595-open/nvidia.ko").unlink()
        (bad,) = self.said(self.report(), "bad")
        self.assertIn("kernel 7.0.0-56 has no NVIDIA driver", bad)
        (self.root / f"boot/initrd.img-{NEW}").unlink()
        (bad,) = self.said(self.report(), "bad")
        self.assertIn("no boot image and no NVIDIA driver", bad)

    def test_new_errors_are_told_from_the_usual_ones(self):
        when = time.strftime("%Y-%m-%d  %H:%M:%S", time.localtime(self.begun(8) - DAY / 2))
        self.history = [f"Start-Date: {when}\nCommandline: apt upgrade\n"
                        "Upgrade: libgl1-mesa-dri:amd64 (26.0.8-1, 26.2.4-1ubuntu1), bash:amd64 (5.2, 5.3)\nEnd-Date: x"]
        self.errors = {"amdgpu 0000:05:00.0: flip_done timed out 77": [8, 9]}
        r = self.report()
        (new,) = self.said(r, "warn")
        self.assertRegex(new, r"^Kernel, amdgpu: 1 error, new since \d+ \w+, after Mesa 26\.2\.4$")
        self.assertIn("Kernel, i2c: 1 error, none new", self.said(r, "info"))
        self.assertEqual([(c["name"], c["old"], c["new"]) for c in r["changes"]], [("Mesa", "26.0.8", "26.2.4")])

    def test_serious_ones_count_however_old(self):
        self.errors = {"NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the bus.": list(range(10))}
        (bad,) = self.said(self.report(), "bad")
        self.assertIn("Xid", bad)

    def test_a_session_cut_short(self):
        self.cut = {7}
        (warn,) = self.said(self.report(), "warn")
        self.assertIn("1 of the last 9 sessions ended without a shutdown", warn)

    def test_half_installed_a_crash_old_lists_and_no_driver(self):
        self.status = {"bluez": "iF "}
        self.put("var/crash/_usr_bin_picom.1000.crash")
        for p in ("var/lib/apt/lists/partial", "var/lib/apt/lists"):
            os.utime(self.root / p, (self.now - 20 * DAY,) * 2)
        self.write("bus/pci/devices/0000:03:00.0/class", "0x028000")
        r = self.report()
        self.assertEqual(self.said(r, "bad"), ["Half installed: bluez"])
        warned = "\n".join(self.said(r, "warn"))
        for what in ("picom", "20 days ago", "No driver for a network device (0000:03:00.0)"):
            self.assertIn(what, warned)

    def test_the_battery(self):
        self.write("class/power_supply/BAT0/energy_full_design", 1000)
        self.write("class/power_supply/BAT0/cycle_count", 870)
        for full, state in ((870, "ok"), (550, "warn"), (300, "bad")):
            self.write("class/power_supply/BAT0/energy_full", full)
            self.assertIn(f"Battery: holds {full // 10}% of when it was new after 870 charges", self.said(self.report(), state))

    def test_the_pop_up_at_login_only_for_what_is_new(self):
        self.errors = {"amdgpu 0000:05:00.0: flip_done timed out 77": [9]}

        def told():
            self.make()
            self.sb.clear_calls()
            self.assertEqual(self.sb.run("xm-drivers", "check").returncode, 0)
            return self.log().count("xm-notify"), self.log()
        n, said = told()
        self.assertEqual(n, 1)
        self.assertIn("xm-notify -u normal drivers", said)
        self.assertIn("amdgpu", said)
        self.assertEqual(told()[0], 0, "told again")
        self.cut = {8}
        n, said = told()
        self.assertEqual(n, 1)
        self.assertNotIn("amdgpu", said)
        self.errors, self.cut = {}, set()
        self.assertEqual(told()[0], 0)
        self.errors = {"amdgpu 0000:05:00.0: flip_done timed out 12": [9]}
        self.assertEqual(told()[0], 1, "it came back, and nothing said so")

    def test_saved(self):
        self.make()
        path = self.sb.run("xm-drivers", "save").stdout.strip()
        self.assertTrue(path.startswith(str(self.sb.home)))
        with open(path) as f:
            self.assertIn("Recent changes", f.read())
        self.assertIn("report saved", self.popups()[0])


REPORT = {
    "made": 0, "machine": "Test", "pending": False, "waiting": ["bluez"], "recommended": [], "firmware": [],
    "versions": [{"group": "Drivers", "name": "Kernel", "installed": "7", "newest": "", "state": "ok", "note": "", "about": "Kernel"}],
    "health": [{"id": "x", "value": "Fine & <well>", "state": "ok", "note": ""}],
    "changes": [{"when": 0, "name": "Mesa", "old": "1", "new": "2"}],
}


NOTES = [{"name": name, "package": f"linux-{name}", "state": state, "more": 3,
          "entries": [{"version": "7.0", "date": "7 Dec 2026", "items": [[False, "Fix <this> & " + "that " * 60], [True, "so"]]}]}
         for name, state in (("NVIDIA", "best"), ("Mesa", "waits"), ("Kernel", "installed"))]


class Panel(Case):
    """What it runs is logged."""
    real = ("xm-drivers-panel",)

    def setUp(self):
        super().setUp()
        self.x = Xvfb(self.sb)
        self.addCleanup(self.x.stop)
        self.answer(json.dumps(REPORT))

    def answer(self, text, notes=json.dumps(NOTES)):
        (self.sb.root / "report").write_text(text)
        (self.sb.root / "notes").write_text(notes)
        self.sb.stub("xm-drivers", LOG_STUB + f"""case "$*" in
  "--json changelog") cat {self.sb.root / "notes"} ;;
  --json*) cat {self.sb.root / "report"} ;;
esac\n""")

    def open(self):
        self.sb.clear_calls()
        self.proc = proc = self.sb.popen("xm-drivers-panel", start_new_session=True)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait()))
        w = wait_for(lambda: self.x._run("xdotool", "search", "--onlyvisible", "--classname",
                                         "^xm-drivers-panel$").stdout.split(), 10, what="the panel")[0]
        wait_for(self.sb.calls, what="it to ask for the report")
        time.sleep(0.4)
        self.x._run("xdotool", "windowfocus", "--sync", w)
        return int(w)

    def after(self, *keys):
        """What it ran, once these keys were pressed and it has closed."""
        self.open()
        for k in keys:
            self.x._run("xdotool", "key", k)
            time.sleep(0.05)
        return self.ran()

    def ran(self):
        """What it ran, but for asking xm-drivers, once it has closed."""
        self.proc.wait(3)
        time.sleep(0.2)
        return [c for c in self.sb.calls() if "--json" not in c]

    def test_keys(self):
        for keys, ran in ((("Return",), ["terminator -u -x xm-drivers do look"]),
                          (("2", "Return"), ["terminator -u -x xm-drivers do update"]),
                          (("Right", "Down", "Right", "Return"), ["terminator -u -x xm-drivers do update"]),
                          (("7", "Up", "Return"), ["terminator -u -x xm-drivers do log"]),
                          (("7", "Return"), ["xm-drivers save"]), (("2", "Escape"), [])):
            with self.subTest(keys=keys):
                self.assertEqual(self.after(*keys), ran)

    def test_what_has_nothing_to_do_does_nothing(self):
        self.assertEqual(self.after("4", "Return", "Escape"), [])   # no firmware waits

    def test_the_mouse(self):
        g = self.x.info(self.open())
        for y in (g["height"] - 34 - 43, g["height"] - 34):   # the last action, then Enter
            self.x._run("xdotool", "mousemove", str(g["x"] + 60), str(g["y"] + y), "click", "1")
            time.sleep(0.1)
        self.assertEqual(self.ran(), ["xm-drivers save"])

    def press(self, *keys):
        for k in keys:
            self.x._run("xdotool", "key", k)
            time.sleep(0.4)

    def picture(self, w):
        g = self.x.info(w)
        return ImageGrab.grab((g["x"], g["y"], g["x"] + g["width"], g["y"] + g["height"]), xdisplay=self.x.display).tobytes()

    def test_the_changelogs_are_read_in_the_panel(self):
        """No terminal; Escape goes back to the versions, then closes it."""
        for notes in (json.dumps(NOTES), "[]", "oops"):
            with self.subTest(notes=notes[:5]):
                self.answer(json.dumps(REPORT), notes)
                w = self.open()
                size = self.x.info(w)
                self.press("5")
                versions = self.picture(w)
                self.press("Return")
                self.assertEqual(self.sb.calls()[-1], "xm-drivers --json changelog")
                self.assertNotEqual(self.picture(w), versions, "nothing to read")
                self.press("Down", "Page_Down", "Escape")
                self.assertIsNone(self.proc.poll(), "Escape closed it")
                self.assertEqual(self.picture(w), versions, "not back at the versions")
                self.assertEqual(self.x.info(w), size, "it changed its size")
                self.press("Escape")
                self.proc.wait(3)
                self.assertFalse([c for c in self.sb.calls() if c.startswith("terminator")])

    def test_a_click_on_a_driver_opens_its_changelog(self):
        w = self.open()
        g = self.x.info(w)
        self.x._run("xdotool", "mousemove", str(g["x"] + 60), str(g["y"] + 122), "click", "1")
        time.sleep(0.6)
        self.assertEqual(self.sb.calls()[-1], "xm-drivers --json changelog")
        self.press("Return")          # back, not the action picked before
        self.assertIsNone(self.proc.poll())
        self.press("Escape")
        self.proc.wait(3)
        self.assertFalse([c for c in self.sb.calls() if c.startswith("terminator")])

    def test_what_takes_seconds_is_asked_for_after(self):
        self.answer(json.dumps({**REPORT, "pending": True}))
        self.open()
        self.assertEqual(self.sb.calls(), ["xm-drivers --json --quick", "xm-drivers --json"])

    def test_no_answer(self):
        """It opens all the same, and says so; what needs no report still runs."""
        for text in ("", "{}", "[1]", "oops"):
            with self.subTest(answer=text):
                self.answer(text)
                self.assertEqual(self.after("Return"), ["terminator -u -x xm-drivers do look"])


if __name__ == "__main__":
    unittest.main()
