"""The glass windows (help, net panel, night light, theme, workspaces), the real ones
with your xmonad.hs, xm-loading and a real picom in a hidden Xvfb screen: each
appears once and disappears once, however it is closed. They stand over
mid-grey: the window is darker, a frost puff lighter, so whatever comes after
the fade, or a frame of the window coming back in it, is a step the wrong way."""
import re
import time
import unittest

from test_perf import FAKE_FEED
from test_workspace_zoom import ThroughPicom
from xmtest import BIN, repo_scripts, wait_for

BACKDROP = 0x80
NEAR = 3   # two grabs this close are the same brightness


class GlassWindow(ThroughPicom):
    """One of them, opened by its key."""
    real = ("xm-loading", "xm-keys-hold", "xm-netwatch", "xm-nightlight-panel", "xm-theme-panel", "xm-theme", "xm-overview")

    def setUp(self):
        super().setUp()
        self.addCleanup(self.no_crash)
        self.sb.stub("sudo", FAKE_FEED)
        wait_for(lambda: any(b"xm-loading" in c for c in self.running()), what="xm-loading")
        time.sleep(0.3)   # it has its place on the screen's events
        self.window(cls="Backdrop", colour="808080")
        wait_for(lambda: not self.find("xm-sign"), 4, what="the backdrop's logo to finish")

    def no_crash(self):
        """A crash closes it too: xmonad's log has what it printed."""
        self.assertNotIn("Traceback", (self.sb.root / "xmonad.log").read_text())

    def running(self):
        for pid in self.sb.left_running():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    yield f.read()
            except OSError:
                pass

    def find(self, name):
        return self.x._run("xdotool", "search", "--onlyvisible", "--classname", f"^{name}$").stdout.split()

    def press(self, key):
        self.x._run("xdotool", "key", key)

    def open(self, name, key):
        """Opens it; returns a blank corner of it, inside its border."""
        self.press(key)
        w = int(wait_for(lambda: self.find(name), 10, 0.01, what=name)[0])
        self.shown_at = time.monotonic()
        wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == w, what="the focus on it")
        wait_for(lambda: self.x.prop(w, "_XM_LOADING") is None, 4, what="it to have faded in")
        i = self.x.info(w)
        return i["x"] + 8, i["y"] + 8, i["x"] + 12, i["y"] + 12

    def closed(self, name):
        wait_for(lambda: not self.find(name), 3, what="it to close")
        time.sleep(0.5)   # past LINGER_MS: its lock is free again

    def brightness(self, act, corner, secs):
        """The corner's brightness, grab by grab, while act() happens and after."""
        seen = [im.convert("L").getpixel((1, 1)) for im in self.frames(act, corner, secs)]
        self.assertGreater(len(seen), 10, "screen grabs too slow to see a blink")
        return [v for i, v in enumerate(seen) if i == 0 or v != seen[i - 1]]

    def assertOnce(self, seen, start, end, what):
        """From start to end without a step back."""
        self.assertAlmostEqual(seen[0], start, delta=NEAR, msg=f"{what}: not from its start: {seen}")
        self.assertAlmostEqual(seen[-1], end, delta=NEAR, msg=f"{what}: not to its end: {seen}")
        way = 1 if end > start else -1
        back = [(a, b) for a, b in zip(seen, seen[1:]) if (b - a) * way < -NEAR]
        self.assertEqual(back, [], f"{what} more than once, a blink: {seen}")
        self.assertGreaterEqual(len(seen), 4, f"{what} at once, no fade: {seen}")

    def once(self, name, key, *ways):
        corner = self.open(name, key)
        time.sleep(0.2)   # picom has drawn the last step of the fade in
        dark = self.x.pixel(*corner[:2])[0]
        self.assertLess(dark, BACKDROP - 40, "not a see-through dark window")
        for way in ways:
            with self.subTest(closed_by=way):
                if not self.find(name):
                    seen = self.brightness(lambda: self.press(key), corner, 1.2)
                    self.assertOnce(seen, BACKDROP, dark, "appeared")
                    self.open_again(name)
                self.assertOnce(self.brightness(lambda: self.press(way), corner, 0.8), dark, BACKDROP, "disappeared")
                self.closed(name)

    def open_again(self, name):
        w = int(wait_for(lambda: self.find(name), 5, what=name)[0])
        wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == w, what="the focus on it")


class Help(GlassWindow):
    def test_once(self):
        self.once("xm-keys", "alt+slash", "Escape", "alt+slash")


class NetPanel(GlassWindow):
    def test_once(self):
        self.once("xm-netwatch", "ctrl+alt+slash", "Escape", "ctrl+alt+slash")

    def test_closed_as_its_first_numbers_come(self):
        """They come a second after it opens and may widen it: picom showed a
        window with a new size at full strength for a frame, in the middle of
        its fade out."""
        for after in (0.65, 0.75, 0.85):
            with self.subTest(after=after):
                corner = self.open("xm-netwatch", "ctrl+alt+slash")
                time.sleep(max(0, self.shown_at + after - 0.05 - time.monotonic()))
                dark = self.x.pixel(*corner[:2])[0]   # not sooner: the fade in's last step still to draw
                self.assertOnce(self.brightness(lambda: self.press("Escape"), corner, 0.6), dark, BACKDROP,
                                "disappeared")
                self.closed("xm-netwatch")


class NightLight(GlassWindow):
    """Escape and Enter: it faded out, then a frost puff came in its place."""

    def test_once(self):
        self.once("xm-nightlight-panel", "ctrl+alt+z", "Escape", "Return", "ctrl+alt+z")


class Theme(GlassWindow):
    def test_once(self):
        self.once("xm-theme-panel", "ctrl+alt+t", "Escape", "Return", "ctrl+alt+t")


class Workspaces(GlassWindow):
    """Two quick taps open it, one closes it."""

    def press(self, key):
        twice = key == "Super_L" and not self.find("xm-overview")
        self.x._run("xdotool", "key", key, *(("sleep", "0.1", "key", key) if twice else ()))

    def test_once(self):
        self.once("xm-overview", "Super_L", "Escape", "Return", "Super_L")


class LeavingTheWorkspace(GlassWindow):
    """Both views of Super fade out over the workspace you go to: they were
    gone in one frame."""

    def setUp(self):
        super().setUp()
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.other = self.window(cls="Other", colour="e0e0e0")
        self.x.key("ctrl+alt+Left")
        wait_for(lambda: self.x.current_ws() == 0, what="workspace 1")
        time.sleep(0.8)

    def fades(self, keys, corner):
        start = self.x.pixel(*corner[:2])[0]
        seen = self.brightness(lambda: self.press(keys), corner, 1.0)
        self.assertEqual(self.x.current_ws(), 1)
        self.assertOnce(seen, start, 0xe0, f"{keys}: the other workspace")
        self.assertLess(max(b - a for a, b in zip(seen, seen[1:])), (0xe0 - start) * 0.75, f"a jump: {seen}")
        wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == self.other.id, 2, what="the focus there")

    def test_the_windows(self):
        self.press("Super_L")
        wait_for(lambda: self.find("xm-spread"), 5, what="the windows' view")
        time.sleep(0.8)
        self.fades("ctrl+alt+Right", (100, 500, 104, 504))   # beside the one window
        self.closed("xm-spread")

    def test_the_workspaces(self):
        for keys in ("ctrl+alt+Right", "Return"):
            with self.subTest(keys=keys):
                self.x._run("xdotool", "key", "Super_L", "sleep", "0.1", "key", "Super_L")
                w = int(wait_for(lambda: self.find("xm-overview"), 5, what="the workspaces")[0])
                wait_for(lambda: self.x.prop(w, "_XM_LOADING") is None, 4, what="it to have faded in")
                time.sleep(0.3)
                if keys == "Return":
                    self.press("Right")
                    time.sleep(0.3)
                i = self.x.info(w)
                self.fades(keys, (i["x"] + 8, i["y"] + 8, i["x"] + 12, i["y"] + 12))
                self.closed("xm-overview")
                self.x.key("ctrl+alt+Left")
                wait_for(lambda: self.x.current_ws() == 0, what="back")
                time.sleep(0.8)


class Every(unittest.TestCase):
    def test_every_glass_window_is_here(self):
        """A new one: a class above, and xm-loading's GLASS."""
        with open(__file__) as f:
            here = set(re.findall(r'self\.once\("([^"]+)"', f.read()))
        names = set()
        for script in repo_scripts():
            src = (BIN / script).read_text(errors="replace")
            if "\ndef glass(win):" in src:
                names.add(re.search(r'^NAME = "([^"]+)"', src, re.M)[1])
        self.assertGreaterEqual(len(names), 4)
        self.assertEqual(here, names)
        glass = re.search(r"(?m)^GLASS = \{(.*)\}", (BIN / "xm-loading").read_text())[1]
        self.assertEqual(set(re.findall(r'b"([^"]+)"', glass)), names, "xm-loading puffs where it faded out")


if __name__ == "__main__":
    unittest.main()
