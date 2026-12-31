"""The overview (xm-overview), the real one with your xmonad.hs in a hidden Xvfb
screen: a tap of Super shrinks this workspace's windows to beside each other,
two quick ones show all workspaces on a ring."""
import fcntl
import importlib.machinery
import importlib.util
import re
import sys
import threading
import time
import unittest
import unittest.mock

from PIL import Image, ImageChops, ImageGrab

from test_xmonad import XmonadCase
from xmtest import BIN, REPO, SCREEN, Sandbox, Window, Xmonad, Xvfb, wait_for

RED, GREEN, BLUE = (0xAA, 0x33, 0x33), (0x33, 0xAA, 0x33), (0x33, 0x33, 0xAA)
FOCUS = (198, 120, 221)   # the picked one's frame: #c678dd


def script():
    """xm-overview as a module (nothing runs: its main is guarded)."""
    loader = importlib.machinery.SourceFileLoader("xm_overview", str(BIN / "xm-overview"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("xm_overview", loader))
    with unittest.mock.patch.object(sys, "dont_write_bytecode", True):   # no __pycache__ in xmonad/bin
        loader.exec_module(mod)
    return mod


class Ring(unittest.TestCase):
    """What the ring shows (workspaces counted from 0)."""

    def test_arrows_turn_it_only_past_the_middle(self):
        step = script().step
        self.assertEqual(step(0, 0, 1), (0, 1))    # 1 | 2: to the other one
        self.assertEqual(step(0, 1, 1), (1, 1))    # on to 3: 2 | 3
        self.assertEqual(step(1, 1, -1), (1, 0))
        self.assertEqual(step(0, 0, -1), (-1, 0))  # to 9: 9 | 1

    def test_one_picked_at_a_side(self):
        """By the mouse: a click brings it to the middle, arrows go on from it."""
        step = script().step
        self.assertEqual([step(0, 2, 0), step(0, -1, 0)], [(1, 1), (-1, 0)])
        self.assertEqual([step(0, 2, -1), step(0, -1, 1)], [(0, 1), (0, 0)])
        self.assertEqual([step(0, 2, 1), step(0, -1, -1)], [(2, 1), (-2, 0)])

    def test_two_in_the_middle_one_at_each_side(self):
        mod = script()
        self.assertEqual([tuple(round(n, 6) for n in mod.place(d, 346)[1:]) for d in (-1, 0, 1, 2)],
                         [(mod.SIDE, mod.DIM), (1, 1), (1, 1), (mod.SIDE, mod.DIM)])
        self.assertEqual([mod.place(d, 346)[2] for d in (-2, 3, 4)], [0, 0, 0], "the others are hidden")
        self.assertEqual(mod.place(-1, 346)[0], -mod.place(2, 346)[0])

    def test_turning_it_nothing_jumps_or_overlaps(self):
        mod = script()
        for i in range(-200, 300):
            x, scale, _ = mod.place(i / 100, 346)
            self.assertLess(abs(mod.place(i / 100 + 0.01, 346)[0] - x), 6, f"a jump at {i / 100}")
            x2, scale2, seen = mod.place(i / 100 + 1, 346)
            if i > -150 and seen:
                self.assertGreater(x2 - x, 346 * (scale + scale2) / 2, f"an overlap at {i / 100}")

    def test_the_programs_as_a_haskell_list(self):
        listed = script().listed
        self.assertEqual(listed([], 30), "[]")
        self.assertEqual(listed(["Claude", "LibreWolf"], 30), "[Claude, LibreWolf]")
        self.assertEqual(listed(["Claude", "LibreWolf"], 18), "[Claude, ..]")
        self.assertEqual(listed(["Claude", "LibreWolf"], 5), "[..]")

    def test_the_prompt_says_what_enter_does(self):
        command = script().command
        self.assertEqual(command(1, 1, 0), 'windows $ W.view "3"')
        self.assertEqual(command(9, 0, 0), "pure ()")
        self.assertEqual(command(0, 2, 0), "take 2 . drop 1 $ cycle workspaces")
        self.assertEqual(command(0, -1, 0), "take 2 . drop 8 $ cycle workspaces")


class Beside(unittest.TestCase):
    """Where the windows go."""
    ROOM = (60, 80, 1800, 900)

    def test_all_by_one_scale_in_the_room_and_apart(self):
        mod = script()
        for sizes in ([(1900, 1000)], [(950, 1000), (950, 500), (950, 500)], [(950, 1000)] * 9, [(300, 200)],
                      [(400, 3000)] * 2, [(1900, 1000)] * 5, [(950, 1000)] + [(950, 120)] * 8):
            with self.subTest(sizes=sizes):
                boxes = mod.beside(sizes, self.ROOM)
                scales = {round(got / size, 6) for b, s in zip(boxes, sizes) for got, size in zip(b[2:], s)}
                self.assertEqual(len(scales), 1, "one is larger than it should be")
                self.assertLessEqual(max(scales), mod.LARGEST)
                for x, y, w, h in boxes:
                    self.assertGreaterEqual(x, 60 - 0.01)
                    self.assertGreaterEqual(y, 80 - 0.01)
                    self.assertLessEqual(x + w, 1860.01)
                    self.assertLessEqual(y + h, 980.01)
                for i, (x, y, w, h) in enumerate(boxes):
                    for u, v, k, m in boxes[i + 1:]:
                        self.assertTrue(x + w + mod.GAP <= u + 0.01 or u + k + mod.GAP <= x + 0.01
                                        or y + h + mod.GAP <= v + 0.01 or v + m + mod.GAP <= y + 0.01, "too close")

    def test_more_rows_only_when_they_show_larger(self):
        mod = script()

        def rows(sizes):
            return len({round(y + h / 2) for _, y, _, h in mod.beside(sizes, self.ROOM)})
        self.assertEqual([rows([(950, 1000)] * n) for n in (1, 2, 3)], [1, 1, 1])
        self.assertEqual([rows([(1900, 1000)] * n) for n in (2, 5, 9)], [1, 2, 3])

    def test_up_and_down_go_to_the_nearest_in_the_next_row(self):
        mod = script()
        panes = [unittest.mock.Mock(spot=box) for box in mod.beside([(1900, 1000)] * 5, self.ROOM)]
        rows = {}
        for p in panes:
            rows.setdefault(round(p.spot[1] + p.spot[3] / 2), []).append(p)
        top, low = (rows[y] for y in sorted(rows))
        self.assertIs(mod.above_or_below(panes, top[0], 1), low[0])
        self.assertIs(mod.above_or_below(panes, low[-1], -1), top[-1])
        self.assertIs(mod.above_or_below(panes, top[0], -1), low[0], "not round")
        one = [unittest.mock.Mock(spot=(x, 0, 90, 90)) for x in (0, 100, 200)]
        self.assertIs(mod.above_or_below(one, one[2], 1), one[0])


class SuperTap(XmonadCase):
    """When Super opens it; the program itself is a stub that only logs."""

    def opened(self, what="xm-overview windows"):
        return self.sb.calls().count(what)

    def taps(self, *gaps):
        """Super, and again after each gap (seconds)."""
        self.x._run("xdotool", "key", "Super_L", *(a for g in gaps for a in ("sleep", str(g), "key", "Super_L")))

    def test_two_quick_taps_are_the_workspaces(self):
        """The windows' view starts at the first, and sees on the root window
        that it isn't wanted."""
        self.taps()
        wait_for(self.opened, 2, what="the windows")
        self.assertEqual(self.x.root_prop("_XM_OVERVIEW").split(",")[0], "1")
        time.sleep(0.5)
        self.taps(0.15)
        wait_for(lambda: self.opened("xm-overview"), 2, what="the workspaces")
        self.assertEqual(self.x.root_prop("_XM_OVERVIEW").split(",")[0], "2")
        self.assertEqual((self.opened(), self.opened("xm-overview")), (2, 1))

    def test_two_slow_taps_or_a_key_between_are_not(self):
        self.taps(0.6)
        wait_for(lambda: self.opened() == 2, 2, what="two taps")
        time.sleep(0.5)
        self.x._run("xdotool", "key", "Super_L", "key", "super+t", "key", "Super_L")
        wait_for(lambda: self.opened() == 4, 2, what="two more")
        self.assertEqual(self.opened("xm-overview"), 0)

    def test_the_second_press_already_calls_the_windows_off(self):
        """They wait only that long. Held, it isn't a tap: nothing opens."""
        self.x._run("xdotool", "key", "Super_L", "sleep", "0.1", "keydown", "Super_L")
        wait_for(lambda: self.x.root_prop("_XM_OVERVIEW").split(",")[0] == "2", 2, what="the windows called off")
        time.sleep(0.5)
        self.x._run("xdotool", "keyup", "Super_L")
        time.sleep(0.2)
        self.assertEqual((self.opened(), self.opened("xm-overview")), (1, 0))

    def test_the_windows_wait_as_long_as_a_second_press_counts(self):
        source = (REPO / "xmonad/xmonad.hs").read_text()
        self.assertEqual(int(re.search(r"(?m)^twiceTime = (\d+)", source)[1]), script().TWICE)

    def test_a_third_tap_is_a_first_one(self):
        self.taps(0.1, 0.1)
        wait_for(lambda: self.opened() == 2, 2, what="the third")
        self.assertEqual(self.opened("xm-overview"), 1)
        self.assertEqual(self.x.root_prop("_XM_OVERVIEW").split(",")[0], "1")

    def test_a_tap_opens_it_super_with_a_letter_does_not(self):
        self.x.key("super+t")
        self.wait_calls("telegram-desktop")   # Super+letter works as before
        self.x.key("super+space")
        self.wait_calls("xm-kbd next")
        time.sleep(0.2)
        self.assertEqual(self.opened(), 0, "Super+T counted as a tap")
        self.x.key("Super_L")
        wait_for(self.opened, 2, what="the overview")
        self.assertEqual(self.opened(), 1)

    def test_with_num_lock_on(self):
        """On after every login: X tells it apart from no lock at all."""
        self.x._run("xdotool", "key", "Num_Lock")
        self.x._run("xdotool", "key", "Super_L")
        wait_for(self.opened, 2, what="the overview")

    def test_held_long_it_is_no_tap(self):
        self.x._run("xdotool", "keydown", "Super_L")
        time.sleep(0.6)
        self.x._run("xdotool", "keyup", "Super_L")
        time.sleep(0.3)
        self.assertEqual(self.opened(), 0)

    def test_xmonad_keeps_the_pictures_on_every_start(self):
        self.wait_calls("xm-overview watch")
        self.sb.clear_calls()
        self.xm.restart()
        self.wait_calls("xm-overview watch", 5)


class Opened(XmonadCase):
    real = ("xm-overview", "xm-loading")
    TAPS = ("Super_L",)

    def setUp(self):
        super().setUp()
        self.addCleanup(self.no_crash)

    def no_crash(self):
        """A crash closes it too: xmonad's log has what it printed."""
        self.assertNotIn("Traceback", (self.sb.root / "xmonad.log").read_text())

    def find(self):
        return self.x._run("xdotool", "search", "--onlyvisible", "--classname", "^xm-overview$").stdout.split()

    def open(self):
        self.x._run("xdotool", "key", *self.TAPS)
        return self.opened()

    def opened(self):
        w = int(wait_for(self.find, 5, what="the overview")[0])
        wait_for(lambda: self.x.prop(w, "_XM_LOADING") is None, 4, what="it to have faded in")
        wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == w, what="the focus on it")
        return w

    def closed(self):
        """Its program too: a tap while that still ends opens nothing (its
        lock), or has xmonad bring back the hidden window about to go."""
        wait_for(lambda: not self.find() and self.ended() and not self.exists(), 3, what="it to close")

    def exists(self):
        return self.x._run("xdotool", "search", "--classname", "^xm-overview$").stdout.split()

    def ended(self):
        with open(self.sb.run_dir / "xm-overview.lock") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return False
        return True


class View(Opened):
    """What the tests of the windows' view share."""

    def spread(self):
        return self.x._run("xdotool", "search", "--onlyvisible", "--classname", "^xm-spread$").stdout.split()

    def grab(self):
        return ImageGrab.grab(xdisplay=self.x.display).convert("RGB")

    def boxes(self, shot=None):
        """Where each colour is on the screen: (left, top, right, bottom)."""
        shot = shot or self.grab()
        out = {}
        for c in (RED, GREEN, BLUE):
            r, g, b = (band.point([255 * (v == want) for v in range(256)]) for band, want in zip(shot.split(), c))
            box = ImageChops.multiply(ImageChops.multiply(r, g), b).getbbox()
            if box:
                out[c] = box
        return out

    def open(self):
        """Opens it and waits till they stand beside each other."""
        self.x.key("Super_L")
        w = int(wait_for(self.spread, 5, what="the windows' view")[0])
        time.sleep(script().MOVE)
        before = None
        while before != (before := self.boxes()):
            time.sleep(0.05)
        return w

    def closed(self):
        wait_for(lambda: not self.spread(), 3, what="it to close")

    def picked(self):
        """The one with the bright frame."""
        shot = self.grab()
        return [c for c, (x, y, _, bottom) in self.boxes(shot).items()
                if FOCUS in [shot.getpixel((x - i, (y + bottom) // 2)) for i in range(1, 6)]]

    def picks(self, colour):
        wait_for(lambda: self.picked() == [colour], 2, what=f"{colour} picked")

    def middle(self, colour):
        x, y, right, bottom = self.boxes()[colour]
        return str((x + right) // 2), str((y + bottom) // 2)

    def focused(self, window):
        wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == window.id, 2, what="the focus on it")


class Windows(View):
    """One tap: this workspace's windows beside each other."""

    def setUp(self):
        super().setUp()
        self.red = self.window(cls="Red", colour="aa3333")
        self.green = self.window(cls="Green", colour="33aa33")
        self.blue = self.window(cls="Blue", colour="3333aa")   # the main one; the focus is on it

    def test_all_shrink_beside_each_other(self):
        """In the order they stood, by one scale, the focused one picked, none
        of another workspace's."""
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.window(cls="Other", colour="ffff00")
        self.x.key("ctrl+alt+Left")
        wait_for(lambda: self.x.current_ws() == 0, what="workspace 1")
        time.sleep(0.2)
        full = self.boxes()
        self.open()
        shot = self.grab()
        small = self.boxes(shot)
        self.assertEqual(sorted(small, key=lambda c: small[c][0]), [BLUE, GREEN, RED])
        self.assertLess(small[BLUE][2], small[GREEN][0])
        self.assertLess(small[GREEN][2], small[RED][0])
        scales = [(small[c][i + 2] - small[c][i]) / (full[c][i + 2] - full[c][i]) for c in small for i in (0, 1)]
        self.assertLess(max(scales) - min(scales), 0.02, scales)
        self.assertLessEqual(max(scales), script().LARGEST)
        self.assertEqual(self.picked(), [BLUE])
        self.assertNotIn((255, 255, 0), {c for _, c in shot.getcolors(1 << 24)})

    def test_from_their_places_and_back_to_the_pixel(self):
        """Nothing jumps: it starts as the screen was, ends so, and they only
        get smaller on the way in, larger on the way out."""
        before = self.grab()
        self.assertEqual(set(self.boxes(before)), {RED, GREEN, BLUE})
        for keys, way in (("Super_L", -1), ("Escape", 1)):
            with self.subTest(keys=keys):
                self.x.key(keys)
                widths, end = [], time.monotonic() + 1.2
                while time.monotonic() < end:
                    line = ImageGrab.grab(bbox=(0, SCREEN[1] // 2, SCREEN[0], SCREEN[1] // 2 + 1),
                                          xdisplay=self.x.display).convert("RGB")   # one line: ~200 a second
                    widths.append(sum(n for n, c in line.getcolors(SCREEN[0]) if c == BLUE))
                self.assertGreater(len(set(widths)), 3, f"no motion seen: {widths}")
                self.assertEqual([(a, b) for a, b in zip(widths, widths[1:]) if (b - a) * way < 0], [], widths)
        self.closed()
        self.assertIsNone(ImageChops.difference(before, self.grab()).getbbox())

    def test_arrows_pick_and_enter_goes(self):
        self.open()
        self.x.key("Right")
        self.picks(GREEN)
        self.x.key("Left", "Left")   # from the first on to the last
        self.picks(RED)
        self.assertEqual(self.x.window_id_prop("_NET_ACTIVE_WINDOW"), self.blue.id, "an arrow only picks")
        self.x.key("Return")
        self.closed()
        self.focused(self.red)

    def test_the_mouse_picks_a_click_goes(self):
        """It ends over another window: that one doesn't take the focus."""
        self.open()
        self.x._run("xdotool", "mousemove", *self.middle(GREEN))
        self.picks(GREEN)
        self.x._run("xdotool", "click", "5")   # the wheel: the next one
        self.picks(RED)
        self.x._run("xdotool", "mousemove", *self.middle(GREEN))
        self.picks(GREEN)
        x, y = self.middle(BLUE)
        at = int(x) + 5, int(y)
        self.x._run("xdotool", "mousemove", *map(str, at), "sleep", "0.1", "click", "1")
        self.closed()
        self.focused(self.blue)
        self.open()
        x, y, right, bottom = self.boxes()[GREEN]
        self.x._run("xdotool", "mousemove", str(x + 5), str(bottom - 5), "sleep", "0.1", "click", "1")   # over blue's or red's place
        self.closed()
        time.sleep(0.4)
        self.focused(self.green)

    def test_escape_super_and_a_click_beside_them_stay(self):
        for leave in (("key", "Escape"), ("key", "Super_L"), ("mousemove", "20", "1000", "click", "1")):
            with self.subTest(leave=leave):
                self.x.key("alt+Tab")   # not the first one
                time.sleep(0.6)         # its zoom; and no second tap
                before = self.x.window_id_prop("_NET_ACTIVE_WINDOW")
                self.open()
                self.x.key("Right")
                self.x._run("xdotool", *leave)
                self.closed()
                wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == before, what="the focus back")
                self.assertTrue(self.typed_into(before), "the keyboard isn't back")

    def typed_into(self, w):
        """Has this window the keyboard?"""
        return self.x._run("xdotool", "getwindowfocus").stdout.strip() == str(w)

    def test_started_again_it_closes(self):
        """As an xmonad from before an update does at every tap, till Alt+Q."""
        before = self.grab()
        self.open()
        self.x._run("xm-overview", "windows")
        self.closed()
        self.focused(self.blue)
        self.assertIsNone(ImageChops.difference(before, self.grab()).getbbox())

    def test_alt_tab_closes_it(self):
        self.open()
        self.x.key("alt+Tab")
        self.closed()
        self.focused(self.green)

    YELLOW, CYAN = (0xFF, 0xFF, 0), (0, 0xFF, 0xFF)

    def next_door(self):
        """Two windows on workspace 2, the focus on the cyan one."""
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.yellow = self.window(cls="Yellow", colour="ffff00")
        self.cyan = self.window(cls="Cyan", colour="00ffff")
        time.sleep(0.3)
        shot = self.grab()
        self.x.key("ctrl+alt+Left")
        wait_for(lambda: self.x.current_ws() == 0, what="workspace 1")
        time.sleep(0.3)
        return shot

    def goes(self, *keys, to):
        self.x.key(*keys)
        wait_for(lambda: self.x.current_ws() == to, 2, what=f"workspace {to + 1}")
        time.sleep(0.8)
        self.assertEqual(len(self.spread()), 1, "it closed")

    def there(self):
        """The colours on the screen: yellow, cyan and those of workspace 1."""
        seen = {c for _, c in self.grab().getcolors(1 << 24)}
        return seen & {RED, GREEN, BLUE, self.YELLOW, self.CYAN}

    def test_it_goes_along_to_another_workspace(self):
        """Its windows beside each other, the focused one picked; closed, it
        is that workspace to the pixel."""
        before = self.next_door()
        self.open()
        self.goes("ctrl+alt+Right", to=1)
        self.assertEqual(self.there(), {self.YELLOW, self.CYAN})
        line = self.grab().crop((0, SCREEN[1] // 2, SCREEN[0], SCREEN[1] // 2 + 1))
        row = [line.getpixel((x, 0)) for x in range(SCREEN[0])]
        self.assertLess(row.count(self.CYAN), SCREEN[0] * 0.45, "at its full size")
        self.assertIn(FOCUS, row[row.index(self.CYAN) - 6:row.index(self.CYAN)], "the focused one isn't picked")
        self.assertNotIn(FOCUS, row[row.index(self.YELLOW) - 6:row.index(self.YELLOW)])
        self.x.key("Escape")
        self.closed()
        self.focused(self.cyan)
        time.sleep(0.2)
        self.assertIsNone(ImageChops.difference(before, self.grab()).getbbox())

    def test_there_the_keys_pick_and_enter_goes(self):
        self.next_door()
        self.open()
        self.goes("ctrl+alt+Right", to=1)
        self.x.key("Right", "Return")
        self.closed()
        self.focused(self.yellow)
        self.assertEqual(self.x.current_ws(), 1)

    def test_it_slides(self):
        """One way without a jump, the next ones in from the right."""
        self.next_door()
        self.open()
        for keys, way in (("ctrl+alt+Right", -1), ("ctrl+alt+Left", 1)):
            with self.subTest(keys=keys):
                key = threading.Thread(target=self.x.key, args=(keys,))   # it starts before key() is back
                key.start()
                self.addCleanup(key.join)
                lines, end = [], time.monotonic() + 0.8
                while time.monotonic() < end:
                    lines.append(ImageGrab.grab(bbox=(0, SCREEN[1] // 2, SCREEN[0], SCREEN[1] // 2 + 1),
                                                xdisplay=self.x.display))
                # the last one out; its right edge: the left one is off the screen first
                at = [box[RED][2] for box in map(self.boxes, (line.convert("RGB") for line in lines)) if RED in box]
                self.assertGreater(len(set(at)), 2, f"no motion seen: {at}")
                self.assertEqual([(a, b) for a, b in zip(at, at[1:]) if (b - a) * way < 0], [], at)

    def test_quickly_there_and_back(self):
        self.next_door()
        self.open()
        for keys, to, colours in ((("Right", "Right", "Left"), 1, {self.YELLOW, self.CYAN}),
                                  (("Left", "Right", "Left"), 0, {RED, GREEN, BLUE})):
            with self.subTest(keys=keys):
                self.goes(*(f"ctrl+alt+{k}" for k in keys), to=to)
                self.assertEqual(self.there(), colours)
        self.x.key("Escape")
        self.closed()
        self.focused(self.blue)

    def test_an_empty_workspace_on_the_way(self):
        """Nothing to show there; the keys still work and it goes on."""
        self.open()
        self.goes("ctrl+alt+Right", to=1)
        self.assertEqual(self.there(), set())
        self.x.key("Right", "Down")   # nothing to pick
        self.goes("ctrl+alt+Left", to=0)
        self.assertEqual(self.there(), {RED, GREEN, BLUE})
        self.goes("ctrl+alt+Right", to=1)
        self.x.key("Return")
        self.closed()
        self.x.key("ctrl+alt+Left")
        self.focused(self.blue)

    def test_taking_a_window_along(self):
        self.open()
        self.goes("ctrl+alt+shift+Right", to=1)
        self.assertEqual(self.there(), {BLUE})
        self.x.key("Escape")
        self.closed()
        self.focused(self.blue)

    def test_the_mouse_takes_no_focus_on_another_workspace(self):
        """It lies over one window there, the focus belongs to the other."""
        self.next_door()
        i = self.yellow.info()
        self.open()
        self.x._run("xdotool", "mousemove", str(i["x"] + i["width"] // 2), str(i["y"] + i["height"] // 2))
        self.goes("ctrl+alt+Right", to=1)
        self.x.key("Escape")
        self.closed()
        time.sleep(0.4)
        self.focused(self.cyan)

    def test_another_workspace_as_they_go_back(self):
        """Closing already: it doesn't come along."""
        self.next_door()
        self.open()
        self.x._run("xdotool", "key", "Escape", "sleep", "0.05", "key", "ctrl+alt+Right")
        self.closed()
        time.sleep(0.3)
        self.assertEqual(self.x.current_ws(), 1)
        self.focused(self.cyan)

    def test_windows_behind_a_full_one_have_their_picture(self):
        """Full layout: X has none of the two behind, the watcher does. The one
        you pick comes to the front."""
        self.x.key("alt+space", "alt+space")
        wait_for(lambda: not self.red.mapped(), what="the full layout")
        time.sleep(0.3)
        self.open()
        self.assertEqual(set(self.boxes()), {RED, GREEN, BLUE})
        self.assertEqual(self.picked(), [BLUE])
        self.x._run("xdotool", "mousemove", *self.middle(GREEN), "sleep", "0.1", "click", "1")
        self.closed()
        wait_for(self.green.mapped, 2, what="green in front")
        self.focused(self.green)
        self.assertFalse(self.blue.mapped())

    def test_they_are_live(self):
        """A window that draws meanwhile is drawn in it too."""
        self.window(cls="Late", colour="ffff00", paint_delay=100, first_paint="60x40", whole_after=2500)

        def yellow():
            return sum(n for n, c in self.grab().getcolors(1 << 24) if c == (255, 255, 0))
        self.open()
        part = yellow()
        self.assertLess(part, 60 * 40, "drawn whole already: nothing to see")
        wait_for(lambda: yellow() > 20 * 60 * 40, 5, what="its new picture")
        self.assertTrue(self.spread())

    def bar_on_a_bright_wallpaper(self):
        """A bar as yours: a margin round it, wallpaper there. Its place."""
        paper = self.sb.root / "paper.png"
        Image.new("RGB", SCREEN, (200, 200, 200)).save(paper)
        self.x._run("feh", "--no-fehbg", "--bg-fill", str(paper))
        bar = Window(self.x, window_type="dock", cls="xmobar", size=f"{SCREEN[0] - 200}x24", colour="ff00ff",
                     paint_delay=0)
        self.addCleanup(bar.close)
        time.sleep(0.5)
        return bar, bar.info()

    def test_the_blur_goes_on_round_the_bar(self):
        """The bar shows as it was, and what is beside it is dark as the rest:
        that stayed the bright wallpaper."""
        _, b = self.bar_on_a_bright_wallpaper()
        beside = 2, b["y"] + 12   # left of the windows too
        self.assertEqual(self.x.pixel(*beside), (200, 200, 200))
        w = self.open()
        shot = self.grab()
        self.assertEqual({shot.getpixel((x, b["y"] + y)) for x in (b["x"], b["x"] + b["width"] - 1, 500)
                          for y in (0, 12, 23)}, {(255, 0, 255)}, "the bar is covered")
        self.assertLess(max(shot.getpixel(beside)), 80)
        self.assertEqual(shot.getpixel(beside), shot.getpixel((SCREEN[0] // 2, SCREEN[1] - 5)), "not the same blur")
        self.assertEqual([self.x.info(w)[k] for k in ("x", "y", "width", "height")], [0, 0, *SCREEN])
        self.assertGreater(min(y for _, y, _, _ in self.boxes(shot).values()), b["y"] + b["height"] + 20,
                           "a window under the bar")

    def test_opened_on_an_empty_workspace(self):
        """The same view with nothing in it, and it stays; the windows of the
        workspace you go to slide in. It opened all the workspaces."""
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        for close in (("key", "Escape"), ("key", "Super_L"), ("key", "Return"), ("mousemove", "20", "500", "click", "1")):
            with self.subTest(close=close):
                self.open()
                time.sleep(0.6)
                self.assertTrue(self.spread(), "it didn't stay")
                self.assertEqual((self.there(), self.find()), (set(), []))
                self.x.key("Right", "Down")   # nothing to pick
                self.x._run("xdotool", *close)
                self.closed()
                time.sleep(0.3)   # no second tap
        self.open()
        self.goes("ctrl+alt+Left", to=0)
        self.assertEqual(self.there(), {RED, GREEN, BLUE})
        self.goes("ctrl+alt+Right", to=1)
        self.assertEqual(self.there(), set())
        self.x.key("Escape")
        self.closed()

    def test_two_taps_on_an_empty_workspace(self):
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.x._run("xdotool", "key", "Super_L", "sleep", "0.1", "key", "Super_L")
        w = self.opened()
        self.assertIn("Workspaces", self.x.prop(w, "WM_NAME"))
        time.sleep(0.3)
        self.assertEqual((self.find(), self.spread()), ([str(w)], []))

    def test_a_program_opening_on_the_empty_workspace_closes_it(self):
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.open()
        new = self.window(cls="New", colour="ffff00")
        self.closed()
        self.focused(new)

    def test_two_quick_taps_show_only_the_workspaces(self):
        """Also at the end of the time for it: nothing of the windows' view."""
        before = self.boxes()
        for gap in ("0.05", "0.15", "0.2"):
            with self.subTest(gap=gap):
                self.x._run("xdotool", "key", "Super_L", "sleep", gap, "key", "Super_L")
                while (now := self.boxes()) and not self.find():   # grabbed before it is there
                    self.assertEqual(self.spread(), [])
                    self.assertEqual(now, before)
                self.opened()
                self.assertEqual(self.spread(), [])
                self.x.key("Escape")
                Opened.closed(self)
                time.sleep(0.3)

    def test_taps_as_it_goes(self):
        """One brings the windows back, two the workspaces."""
        self.open()
        time.sleep(0.3)
        self.x._run("xdotool", "key", "Escape", "sleep", "0.05", "key", "Super_L")
        time.sleep(0.8)
        self.assertEqual(len(self.spread()), 1)
        self.assertLess(self.boxes()[BLUE][2], self.boxes()[GREEN][0])
        self.assertGreater(self.boxes()[BLUE][1], 50, "back in its place")
        self.x._run("xdotool", "key", "Escape", "sleep", "0.05", "key", "Super_L", "sleep", "0.1", "key", "Super_L")
        # they go as the second tap comes, not once the workspaces have the focus: those are
        # there, still see-through, at most a moment before the windows are gone
        wait_for(self.find, 5, 0.01, what="the workspaces")
        time.sleep(0.12)
        self.assertEqual(self.spread(), [], "both at once")
        self.opened()

    def test_back_again_though_xmonad_moves_the_focus_late(self):
        """Escape has xmonad give a window the focus; busy, it did so only
        after a tap had brought them back, and they went again."""
        self.open()
        self.x._run("xdotool", "key", "Escape", "sleep", "0.05", "key", "Super_L")
        time.sleep(0.15)
        self.x._run("xprop", "-id", str(self.blue.id), "-f", "_XM_JUMP_GO", "32c", "-set", "_XM_JUMP_GO", "1")   # late
        time.sleep(0.8)
        self.assertEqual(len(self.spread()), 1)
        self.x.key("Escape")   # the keys are its own again
        self.closed()


class EmptyMonitor(unittest.TestCase):
    """Two monitors, the second empty: no window tells which one you are on."""

    def test_it_opens_where_you_are(self):
        sb = Sandbox()
        self.addCleanup(sb.cleanup)
        x = Xvfb(sb, size=(2 * SCREEN[0], SCREEN[1]))
        self.addCleanup(x.stop)
        for name, at, output in (("A", 0, "screen"), ("B", SCREEN[0], "none")):
            x._run("xrandr", "--setmonitor", name, f"{SCREEN[0]}/500x{SCREEN[1]}/300+{at}+0", output)
        sb.unstub("xm-overview")
        (sb.realbin / "xm-overview").symlink_to(BIN / "xm-overview")
        xm = Xmonad(x)
        self.addCleanup(xm.stop)
        red = Window(x, cls="Red", colour="aa3333")
        self.addCleanup(red.close)
        wait_for(lambda: red.mapped() and x.current_ws() == 0, what="a window on the first")
        x._run("xdotool", "mousemove", "300", "300")   # the mouse stays there
        x.key("alt+e")
        wait_for(lambda: x.current_ws() == 1, what="the second monitor")
        x.key("Super_L")

        def spread():
            return x._run("xdotool", "search", "--onlyvisible", "--classname", "^xm-spread$").stdout.split()
        w = int(wait_for(spread, 5, what="the windows' view")[0])
        time.sleep(0.6)
        self.assertEqual(spread(), [str(w)], "it didn't stay")
        self.assertEqual([x.info(w)[k] for k in ("x", "y", "width", "height")], [SCREEN[0], 0, *SCREEN])
        x.key("alt+w")   # it doesn't take that monitor's windows over here
        wait_for(lambda: not spread(), 3, what="it to close")
        wait_for(lambda: x.window_id_prop("_NET_ACTIVE_WINDOW") == red.id, 2, what="the focus there")


class BarInView(View):
    """A fullscreen window on one workspace hides the bar there, not on the
    next. With Super's windows open it is there on both: it came and went a
    moment late, and the window behind flashed in its place."""
    real = ("xm-overview", "xm-loading", "xm-bar")
    BAR = (0xFF, 0, 0xFF)

    def setUp(self):
        super().setUp()
        self.bar = Window(self.x, window_type="dock", cls="xmobar", size=f"{SCREEN[0] - 12}x24", colour="ff00ff",
                          paint_delay=0, strut_bottom=30)
        self.addCleanup(self.bar.close)
        wait_for(self.bar.mapped, what="the bar")
        self.x._run("xdotool", "windowmove", str(self.bar.id), "6", str(SCREEN[1] - 30))   # as yours
        self.at = 300, SCREEN[1] - 18
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.green = self.window(cls="Green", colour="33aa33")
        self.x.key("ctrl+alt+Left")
        wait_for(lambda: self.x.current_ws() == 0, what="workspace 1")
        self.red = self.window(cls="Red", colour="aa3333")
        self.blue = self.window(cls="Blue", colour="3333aa")
        self.blue.fullscreen()
        wait_for(lambda: not self.bar.mapped(), what="the bar to hide")
        time.sleep(0.4)

    def strip(self, *keys, secs=1.2):
        """The colours in the bar's place, one after the other, from the key on."""
        key = threading.Thread(target=self.x.key, args=keys)
        x, y = self.at
        seen, end = [], time.monotonic() + secs
        key.start()
        while time.monotonic() < end:
            c = ImageGrab.grab(bbox=(x, y, x + 1, y + 1), xdisplay=self.x.display).convert("RGB").getpixel((0, 0))
            if not seen or seen[-1] != c:
                seen.append(c)
        key.join()
        return seen

    def test_it_comes_with_the_view_stays_and_goes_with_it(self):
        self.assertEqual(self.x.pixel(*self.at), BLUE)
        seen = self.strip("Super_L")
        self.assertEqual((seen[0], seen[-1]), (BLUE, self.BAR), seen)
        self.assertEqual(self.boxes().keys(), {RED, BLUE})
        for keys in ("ctrl+alt+Right", "ctrl+alt+Left", "ctrl+alt+Right", "ctrl+alt+Left"):
            self.assertEqual(self.strip(keys), [self.BAR], f"{keys}: it blinked")
        self.assertEqual(self.x.current_ws(), 0)
        seen = self.strip("Escape")
        self.assertEqual((seen[0], seen[-1]), (self.BAR, BLUE), seen)
        self.closed()
        wait_for(lambda: not self.bar.mapped(), 2, what="the bar hidden again for the fullscreen window")

    def test_it_stays_where_nothing_is_fullscreen(self):
        """Closed there, it was never away; opened there, the same."""
        self.strip("Super_L")
        self.strip("ctrl+alt+Right")
        self.assertEqual(self.strip("Escape"), [self.BAR])
        self.closed()
        self.assertTrue(self.bar.mapped())
        self.assertEqual(self.strip("Super_L"), [self.BAR])
        self.assertEqual(self.strip("ctrl+alt+Left"), [self.BAR])
        self.x.key("Escape")
        self.closed()
        wait_for(lambda: not self.bar.mapped(), 2, what="the bar hidden for the fullscreen window")

    def test_the_mouse_reaches_it(self):
        """Also over a fullscreen window, there from the start or come to."""
        def under():
            self.x._run("xdotool", "mousemove", *map(str, self.at))
            return int(re.search(r"WINDOW=(\d+)", self.x._run("xdotool", "getmouselocation", "--shell").stdout)[1])
        self.strip("Super_L")
        self.assertEqual(under(), self.bar.id)
        self.x.key("Escape")
        self.closed()
        wait_for(lambda: not self.bar.mapped(), 2, what="the bar hidden for the fullscreen window")
        self.assertEqual(under(), self.blue.id)
        self.x.key("ctrl+alt+Right")
        wait_for(self.bar.mapped, 2, what="the bar on workspace 2")
        self.strip("Super_L")
        self.assertEqual(under(), self.bar.id)
        self.strip("ctrl+alt+Left")
        self.assertEqual(under(), self.bar.id)

    def test_after_a_crash_the_bar_hides_again(self):
        """Its last word was "open": that counts only while it runs."""
        self.strip("Super_L")
        self.x._run("xdotool", "search", "--classname", "^xm-spread$", "windowkill")
        self.closed()
        self.x.key("alt+Tab", "alt+Tab")
        wait_for(lambda: not self.bar.mapped(), 3, what="the bar hidden again")

    def no_crash(self):
        if "crash" not in self._testMethodName:
            super().no_crash()


class Overview(Opened):
    """Two taps: all workspaces."""
    TAPS = ("Super_L", "sleep", "0.1", "key", "Super_L")

    def setUp(self):
        super().setUp()
        wait_for(lambda: self.x._run("xprop", "-root", "_NET_SUPPORTED").stdout, what="X")
        self.red = self.window(cls="Red", colour="aa3333")
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        self.green = self.window(cls="Green", colour="33aa33")

    def tile(self, w, d):
        """The middle of a miniature, on the screen: 0 and 1 the two in the
        middle, -1 and 2 the ones at the sides."""
        info, mod = self.x.info(w), script()
        x = mod.place(d, round(SCREEN[0] * mod.SCALE))[0]
        return (round(info["x"] + info["border"] + info["width"] / 2 + x),
                info["y"] + info["border"] + 8 + mod.NUMBER + round(SCREEN[1] * mod.SCALE) // 2)

    def colours(self, w):
        """From the left side to the right one."""
        shot = ImageGrab.grab(xdisplay=self.x.display).convert("RGB")
        return [shot.getpixel(self.tile(w, d)) for d in (-1, 0, 1, 2)]

    def edge(self, w, d):
        """The colour of a miniature's frame, in the middle of its left side."""
        mod = script()
        width = round(SCREEN[0] * mod.SCALE)
        x, y = self.tile(w, d)
        shot = ImageGrab.grab(xdisplay=self.x.display).convert("RGB")
        line = [shot.getpixel((round(x - width * mod.place(d, width)[1] / 2) + i, y)) for i in range(-5, 3)]
        return max(line, key=lambda c: c[2] - c[1])   # the most purple

    def turned(self, w, d, colour):
        wait_for(lambda: self.colours(w)[d + 1] == colour, 2, what=f"{colour} at {d}")

    def test_shows_every_workspace_as_it_looks(self):
        """Red's workspace isn't on screen: X itself has no picture of it.
        The one you are on is in the middle, on the left; Red's beside it is
        see-through (over black here: nothing blurs)."""
        w = self.open()
        info = self.x.info(w)
        self.assertLess(info["width"], SCREEN[0] * 0.7)
        self.assertLess(info["height"], SCREEN[1] * 0.3)
        red, green, empty, _ = self.colours(w)
        self.assertEqual(green, GREEN, "the ones in the middle are opaque")
        self.assertNotIn(empty, (RED, GREEN))
        self.assertGreater(red[0], 2 * red[1], "Red's isn't there")
        self.assertLess(red[0], RED[0] * 0.7, "Red's isn't see-through")
        self.x.key("Left")
        self.turned(w, 0, RED)
        self.turned(w, 1, GREEN)

    def test_the_picture_is_the_last_one(self):
        """At its size then, not the one it opened with: a second window
        halved Red's tile, and that one shows beside it."""
        self.x.key("ctrl+alt+Left")
        wait_for(lambda: self.x.current_ws() == 0, what="workspace 1")
        self.window(cls="Blue", colour="3333aa")
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 1, what="workspace 2")
        time.sleep(0.2)
        w = self.open()
        self.x.key("Left")
        time.sleep(0.4)
        x, y = self.tile(w, 0)
        shot = ImageGrab.grab(xdisplay=self.x.display).convert("RGB")
        self.assertEqual({shot.getpixel((x - 100, y)), shot.getpixel((x + 100, y))}, {RED, BLUE})

    def test_arrows_pick_and_enter_goes(self):
        self.open()
        self.x.key("Left")
        time.sleep(0.2)
        self.assertEqual(self.x.current_ws(), 1, "an arrow only picks")
        self.x.key("Return")
        wait_for(lambda: self.x.current_ws() == 0, 2, what="workspace 1")
        self.closed()
        self.assertTrue(self.red.mapped())
        self.open()
        self.x.key("Left", "Return")   # from the first on to the last
        wait_for(lambda: self.x.current_ws() == 8, 2, what="workspace 9")

    def test_a_tap_as_it_goes_opens_it_again(self):
        """While it fades out, or hidden with the workspace just left: xmonad
        marked the window about to go, and the tap did nothing."""
        for leave, ws in (("Escape", 1), ("Return", 2)):
            with self.subTest(leave=leave):
                self.open()
                if leave == "Return":
                    self.x.key("Right")
                    time.sleep(0.3)
                self.x._run("xdotool", "key", leave, "sleep", "0.06", "key", *self.TAPS)
                time.sleep(0.6)   # the first one is gone
                self.opened()
                self.assertEqual(self.x.current_ws(), ws)
                self.x.key("Escape")
                self.closed()

    def test_a_click_goes(self):
        w = self.open()
        self.x._run("xdotool", "mousemove", *map(str, self.tile(w, 1)), "click", "1")
        wait_for(lambda: self.x.current_ws() == 2, 2, what="workspace 3")
        self.closed()

    def test_a_click_at_a_side_brings_it_to_the_middle(self):
        """Opaque there, and picked: only the next click, or Enter, goes. The
        mouse, still where it clicked, doesn't pick the next one there."""
        w = self.open()
        x, y = self.tile(w, -1)
        self.x._run("xdotool", "mousemove", str(x), str(y), "click", "1")
        self.turned(w, 0, RED)
        self.x._run("xdotool", "mousemove", str(x + 3), str(y))
        time.sleep(0.4)
        self.assertEqual(self.x.current_ws(), 1, "it went there at once")
        self.assertEqual((self.edge(w, 0), self.edge(w, -1) == FOCUS), (FOCUS, False))
        self.x._run("xdotool", "mousemove", *map(str, self.tile(w, 0)), "click", "1")
        wait_for(lambda: self.x.current_ws() == 0, 2, what="workspace 1")
        self.closed()
        w = self.open()   # 1 | 2, 3 at the right
        self.x._run("xdotool", "mousemove", *map(str, self.tile(w, 2)), "click", "1")
        self.turned(w, 0, GREEN)
        self.x.key("Return")
        wait_for(lambda: self.x.current_ws() == 2, 2, what="workspace 3")
        self.closed()

    def test_the_wheel_turns_it(self):
        """Up: the ones before. It goes nowhere, and what is under the mouse
        is picked, wherever the ring has turned."""
        w = self.open()
        self.x._run("xdotool", "mousemove", *map(str, self.tile(w, 0)), "click", "4")
        self.turned(w, 0, RED)
        self.x._run("xdotool", "click", "--repeat", "4", "5")
        time.sleep(0.4)
        self.assertEqual(self.x.current_ws(), 1, "the wheel only turns")
        self.assertNotIn(GREEN, self.colours(w))
        self.x.key("Return")
        wait_for(lambda: self.x.current_ws() == 4, 2, what="workspace 5")
        self.closed()

    def test_the_mouse_at_a_side_picks_but_does_not_turn_it(self):
        """The same bright frame as in the middle, on one only."""
        w = self.open()
        self.assertEqual(self.edge(w, 0), FOCUS)
        for d in (2, -1):
            x, y = self.tile(w, d)
            for i in range(5):
                self.x._run("xdotool", "mousemove", str(x + i), str(y))
            wait_for(lambda: self.edge(w, d) == FOCUS, 2, what=f"the frame at {d}")
            self.assertEqual([self.edge(w, o) == FOCUS for o in (-1, 0, 1, 2)], [o == d for o in (-1, 0, 1, 2)])
        self.assertEqual(self.colours(w)[1], GREEN, "it turned")
        self.assertLess(self.colours(w)[0][0], RED[0] * 0.7, "still see-through")

    def test_super_again_and_escape_stay_here(self):
        for key in ("Super_L", "Escape"):
            with self.subTest(key=key):
                self.open()
                self.x.key("Right", key)
                self.closed()
                self.assertEqual(self.x.current_ws(), 1)
                wait_for(lambda: self.x.window_id_prop("_NET_ACTIVE_WINDOW") == self.green.id,
                         what="the focus back")

    def test_the_mouse_beside_it_does_not_take_the_arrows_away(self):
        w = self.open()
        self.x._run("xdotool", "mousemove", "20", "500")
        time.sleep(0.3)
        self.assertEqual(self.x.window_id_prop("_NET_ACTIVE_WINDOW"), w)
        self.x._run("xdotool", "click", "1")   # a click there closes it
        self.closed()
        self.assertEqual(self.x.current_ws(), 1)

    def test_after_a_screenshot_of_it_the_keys_still_work(self):
        """Flameshot takes the keyboard past xmonad, and X gave it to nobody as
        it closed: with the mouse beside the overview Escape did nothing."""
        for key, ws in (("Escape", 1), ("Return", 0)):
            with self.subTest(key=key):
                w = self.open()
                shot = Window(self.x, cls="flameshot", popup=True, takes_focus=True, size="%dx%d" % SCREEN)
                self.addCleanup(shot.close)
                self.x._run("xdotool", "mousemove", "20", "500")   # where the selection ended
                time.sleep(0.2)
                self.assertEqual(self.find(), [str(w)], "it closed under Flameshot")
                shot.close()
                time.sleep(0.2)
                self.x.key("Left", key)
                self.closed()
                wait_for(lambda: self.x.current_ws() == ws, 2, what=f"workspace {ws + 1}")

    def test_without_the_watcher_it_names_the_program(self):
        """Its pictures went with it (X frees them): no error, a plain tile."""
        for pid in self.sb.left_running():
            with open(f"/proc/{pid}/cmdline") as f:
                if f.read().endswith("xm-overview\0watch\0"):
                    self.sb.run("kill", pid)
        time.sleep(0.3)
        w = self.open()
        self.x.key("Left")
        time.sleep(0.4)
        self.assertNotEqual(self.colours(w)[1], RED)   # opaque, had it a picture
        self.assertEqual(len(self.find()), 1, "it is gone")
        self.x.key("Escape")
        self.closed()

    def test_leaving_the_workspace_closes_it(self):
        self.open()
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == 2, 2, what="workspace 3")
        self.closed()
        self.x.key("ctrl+alt+Left")
        time.sleep(0.5)
        self.assertEqual(self.find(), [], "it came back")


if __name__ == "__main__":
    unittest.main()
