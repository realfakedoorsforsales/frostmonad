"""Where a web link opens (xm-open): which program it belongs to, the menu of
browsers, and going to the window of the one picked. The programs are stubs with
launchers of their own in the sandbox: none of yours is offered or started."""
import importlib.machinery
import importlib.util
import subprocess
import sys
import time
import unittest
import unittest.mock
from urllib.parse import urlsplit

from test_hardware import DMENU
from test_scripts import InstallBase
from test_xmonad import XmonadCase
from xmtest import BIN, LOG_STUB, Sandbox, wait_for


def script():
    """xm-open as a module (nothing runs: its main is guarded)."""
    loader = importlib.machinery.SourceFileLoader("xm_open", str(BIN / "xm-open"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("xm_open", loader))
    with unittest.mock.patch.object(sys, "dont_write_bytecode", True):   # no __pycache__ in xmonad/bin
        loader.exec_module(mod)
    return mod


# launcher: name, command, WM_CLASS, schemes
PROGRAMS = {
    "librewolf": ("LibreWolf", "librewolf %u", "librewolf", "http https"),
    "firefox_firefox": ("Firefox", "firefox %u", "firefox_firefox", "http https"),
    "telegram-desktop_telegram-desktop": ("Telegram", "telegram-desktop -- %U", "TelegramDesktop", "tg"),
}


def launchers(sb, *names):
    """These programs, and no others, are installed."""
    data = sb.root / "data"
    folder = data / "applications"
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        old.unlink()
    for name in names:
        shown, command, cls, schemes = PROGRAMS[name]
        kinds = "".join(f"x-scheme-handler/{s};" for s in schemes.split())
        (folder / f"{name}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={shown}\nExec={command}\nStartupWMClass={cls}\nMimeType={kinds}\n")
    subprocess.run(["update-desktop-database", str(folder)], check=True)
    sb.env["XDG_DATA_DIRS"] = str(data)
    sb.stub("xm-dmenu", DMENU)


class Resolver(unittest.TestCase):
    """The web links that belong to a program, as that program takes them."""

    @classmethod
    def setUpClass(cls):
        cls.apps = script().APPS

    def check(self, scheme, links):
        for link, expected in links.items():
            with self.subTest(link=link):
                u = urlsplit(link)
                given = {s: takes(u) for s, takes in self.apps if takes(u)}
                self.assertEqual(given, {scheme: expected} if expected else {})

    def test_telegram(self):
        self.check("tg", {
            "https://t.me/durov": "tg://resolve?domain=durov",
            "https://T.me/durov/": "tg://resolve?domain=durov",
            "http://www.telegram.me/durov": "tg://resolve?domain=durov",
            "https://durov.t.me": "tg://resolve?domain=durov",
            "https://t.me/s/durov/12": "tg://resolve?domain=durov&post=12",
            "https://t.me/durov/12?comment=3": "tg://resolve?domain=durov&post=12&comment=3",
            "https://t.me/a_group/5/77": "tg://resolve?domain=a_group&post=77&thread=5",
            "https://t.me/some_bot?start=x1": "tg://resolve?domain=some_bot&start=x1",
            "https://t.me/c/123/45": "tg://privatepost?channel=123&post=45",
            "https://t.me/c/123/4/45": "tg://privatepost?channel=123&post=45&thread=4",
            "https://t.me/+AbC-_1": "tg://join?invite=AbC-_1",
            "https://t.me/joinchat/AbC": "tg://join?invite=AbC",
            "https://t.me/+447911123456": "tg://resolve?phone=447911123456",
            "https://t.me/addstickers/Cats": "tg://addstickers?set=Cats",
            "https://t.me/addlist/a-b": "tg://addlist?slug=a-b",
            "https://t.me/proxy?server=a&port=1&secret=b": "tg://proxy?server=a&port=1&secret=b",
            "https://t.me/share/url?url=a&text=b": "tg://msg_url?url=a&text=b",
            # a browser's
            "https://t.me/": None, "https://t.me/login/12345": None, "https://telegram.org/faq": None,
            "https://t.me.evil.example/durov": None, "https://not-t.me/durov": None,
        })

    def test_youtube(self):
        same = ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3", "https://youtu.be/dQw4w9WgXcQ",
                "https://m.youtube.com/shorts/dQw4w9WgXcQ", "https://youtube.com/@someone",
                "https://www.youtube.com/playlist?list=PL1", "https://www.youtube.com/results?search_query=a+b")
        self.check("freetube", {link: link for link in same})
        self.check("freetube", dict.fromkeys(
            ("https://www.youtube.com/", "https://www.youtube.com/premium", "https://www.youtube.com/watch",
             "https://music.youtube.com/watch?v=dQw4w9WgXcQ", "https://youtube.com.evil.example/watch?v=1")))

    def test_steam_signal_claude(self):
        self.check("steam", {"https://store.steampowered.com/app/620/": "steam://openurl/https://store.steampowered.com/app/620/",
                             "https://help.steampowered.com/en/": None})
        self.check("sgnl", {"https://signal.me/#eu/aB1": "sgnl://signal.me/#eu/aB1", "https://signal.group/#CjQ": "sgnl://signal.group/#CjQ",
                            "https://signal.group/": None, "https://signal.org/": None})
        chat = "claude.ai/chat/0198a2b4-1111-4abc-9def-0123456789ab"
        self.check("claude", {f"https://{chat}": f"claude://{chat}", "https://claude.ai/login": None,
                              "https://claude.ai/oauth/authorize?code=1": None})


class Menu(unittest.TestCase):
    real = ("xm-open",)

    def setUp(self):
        self.sb = Sandbox(real=self.real)
        self.addCleanup(self.sb.cleanup)
        launchers(self.sb, *PROGRAMS)

    def open(self, link, picked=None):
        """Opens it and picks this line: what was started, and the menu."""
        self.sb.clear_calls()
        menu = self.sb.root / "calls.log.menu"
        menu.unlink(missing_ok=True)
        self.sb.env["XM_PICK"] = picked or ""
        r = self.sb.run("xm-open", link)
        self.assertEqual(r.returncode, 0, r.stderr)
        wait_for(lambda: not self.busy(), 10, what="xm-open to end")
        lines = [line.split("  ", 1)[1] for line in menu.read_text().splitlines()] if menu.exists() else None
        return [c for c in self.sb.calls() if not c.startswith("xm-dmenu")], lines

    def busy(self):
        return self.sb.left_running()

    def test_any_link_offers_the_browsers(self):
        started, menu = self.open("https://example.org/a?b=1&c='d e'", "Firefox")
        self.assertCountEqual(menu, ["LibreWolf", "Firefox"])
        self.assertEqual(started, ["firefox https://example.org/a?b=1&c='d e'"])

    def test_the_one_picked_last_is_on_top(self):
        for name in ("Firefox", "LibreWolf", "Firefox"):
            self.open("https://example.org/", name)
            self.assertEqual(self.open("https://example.org/")[1][0], name)

    def test_a_program_s_link_offers_it_first(self):
        started, menu = self.open("https://t.me/durov", "Telegram")
        self.assertEqual((menu[0], len(menu)), ("Telegram", 3))
        self.assertEqual(started, ["telegram-desktop -- tg://resolve?domain=durov"])
        # a browser gets the link as it was, and Telegram stays on top after it
        self.assertEqual(self.open("https://t.me/durov", "Firefox")[0], ["firefox https://t.me/durov"])
        self.assertEqual(self.open("https://t.me/durov")[1][:2], ["Telegram", "Firefox"])

    def test_one_not_installed_isn_t_offered(self):
        launchers(self.sb, "librewolf", "firefox_firefox")
        self.assertCountEqual(self.open("https://t.me/durov")[1], ["LibreWolf", "Firefox"])

    def test_escape_opens_nothing(self):
        started, menu = self.open("https://example.org/")
        self.assertTrue(menu)
        self.assertEqual(started, [])

    def test_the_menu_names_the_site(self):
        self.open("https://user:secret@www.example.org:8080/path")
        (asked,) = [c for c in self.sb.calls() if c.startswith("xm-dmenu")]
        self.assertTrue(asked.endswith("-p Open www.example.org in"), asked)

    def test_nothing_to_choose_no_menu(self):
        launchers(self.sb, "librewolf")
        self.assertEqual(self.open("https://example.org/"), (["librewolf https://example.org/"], None))
        launchers(self.sb)
        started, menu = self.open("https://example.org/")
        self.assertIsNone(menu)
        self.assertEqual(len(started), 1)
        self.assertRegex(started[0], r"^xm-notify .*No browser to open it in https://example\.org/$")

    def test_only_web_links(self):
        for link in ("file:///etc/passwd", "--help", "javascript:alert(1)"):
            self.assertNotEqual(self.sb.run("xm-open", link).returncode, 0, link)
        self.assertEqual(self.sb.calls(), [])

    def test_who_opened_it_goes_on_and_two_links_ask_in_turn(self):
        """xdg-open waits for its program: one that stands still meanwhile did
        so as long as the menu was open. dmenu gives up with another one open."""
        go = self.sb.root / "go"
        self.sb.stub("xm-dmenu", f'{LOG_STUB}cat >/dev/null\nwhile [ ! -e "{go}" ]; do sleep 0.05; done\nexit 1\n')
        asked = lambda: [c for c in self.sb.calls() if c.startswith("xm-dmenu")]
        for link in ("https://one.example/", "https://two.example/"):
            self.sb.run("xm-open", link, timeout=5)   # back with the menu still open
        wait_for(asked, what="the first menu")
        time.sleep(0.7)
        self.assertEqual(len(asked()), 1, "two menus at once")
        go.touch()
        wait_for(lambda: len(asked()) == 2, what="the second menu")


class GoThere(XmonadCase):
    """Picked: to the window that got the link if the program is open, on
    whatever workspace; started if not."""
    real = ("xm-open", "xm-popjump")

    def setUp(self):
        super().setUp()
        launchers(self.sb, *PROGRAMS)

    def active(self):
        return self.x.window_id_prop("_NET_ACTIVE_WINDOW")

    def next_workspace(self):
        ws = self.x.current_ws()
        self.x.key("ctrl+alt+Right")
        wait_for(lambda: self.x.current_ws() == ws + 1, what="the next workspace")

    def title(self, w, text):
        self.sb.run("xprop", "-id", w.id, "-f", "_NET_WM_NAME", "8u", "-set", "_NET_WM_NAME", text)

    def open(self, link, picked):
        self.sb.env["XM_PICK"] = picked
        self.sb.run("xm-open", link)

    def test_to_a_browser_on_another_workspace(self):
        wolf = self.window(cls="librewolf")
        self.next_workspace()
        self.window(cls="Other")
        self.open("https://example.org/", "LibreWolf")
        wait_for(lambda: self.active() == wolf.id, what="LibreWolf focused")
        self.assertEqual(self.x.current_ws(), 0)
        self.wait_calls("librewolf https://example.org/")
        wait_for(lambda: self.x.prop(wolf.id, "_XM_JUMP_GO") is None, what="the jump's marks off again")

    def test_to_the_program_the_link_belongs_to(self):
        telegram = self.window(cls="TelegramDesktop")
        self.window(cls="librewolf")
        self.open("https://t.me/durov", "Telegram")
        wait_for(lambda: self.active() == telegram.id, what="Telegram focused")
        self.wait_calls("telegram-desktop -- tg://resolve?domain=durov")

    def test_not_open_it_is_started_here(self):
        self.window(cls="librewolf")
        self.next_workspace()
        other = self.window(cls="Other")
        self.open("https://example.org/", "Firefox")
        self.wait_calls("firefox https://example.org/")
        wait_for(lambda: all(b"xm-open" not in c for c in self.running()), what="xm-open to end")
        self.assertEqual((self.x.current_ws(), self.active()), (1, other.id), "it went to another browser")

    def running(self):
        out = []
        for pid in self.sb.left_running():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    out.append(f.read())
            except OSError:
                pass
        return out

    def test_several_windows_to_the_one_that_got_it(self):
        first, second = self.window(cls="librewolf"), self.window(cls="librewolf")
        for w in (first, second):
            self.title(w, "Old page")
        for got in (second, first):
            with self.subTest(window="second" if got is second else "first"):
                self.next_workspace()
                self.window(cls="Other")
                self.sb.stub("librewolf", f"{LOG_STUB}sleep 0.3\nxprop -id {got.id} -f _NET_WM_NAME 8u -set _NET_WM_NAME 'Page {got.id}'\n")
                self.open("https://example.org/", "LibreWolf")
                wait_for(lambda: self.active() == got.id, what="the window with the new page")

    def test_never_to_a_private_window(self):
        """No link opens in one: LibreWolf opens a new window, here."""
        private = self.window(cls="librewolf")
        self.title(private, "LibreWolf Private Browsing")
        self.next_workspace()
        other = self.window(cls="Other")
        self.open("https://example.org/", "LibreWolf")
        self.wait_calls("librewolf https://example.org/")
        time.sleep(0.5)
        self.assertEqual(self.active(), other.id)
        new = self.window(cls="librewolf")
        time.sleep(0.5)
        self.assertEqual((self.x.current_ws(), self.active()), (1, new.id))

    def test_from_a_private_window_to_the_one_that_got_it(self):
        public = self.window(cls="librewolf")
        self.title(public, "Old page")
        self.next_workspace()
        private = self.window(cls="librewolf")
        self.title(private, "LibreWolf Private Browsing")
        self.sb.stub("librewolf", f"{LOG_STUB}sleep 0.3\nxprop -id {public.id} -f _NET_WM_NAME 8u -set _NET_WM_NAME New\n")
        self.open("https://example.org/", "LibreWolf")
        wait_for(lambda: self.active() == public.id, what="the window with the new page")


class SessionDefault(InstallBase):
    """After install.sh every program's links come to xm-open, in the xmonad
    session only."""

    def setUp(self):
        super().setUp()
        launchers(self.sb, "librewolf")
        self.install()
        self.sb.unstub("xdg-open")
        self.sb.env["DISPLAY"] = ":nowhere"   # xdg-open looks for it before anything else

    def says(self, script):
        path = self.sb.home / ".local/bin" / script
        path.write_text(f'#!/bin/sh\nprintf "%s\\n" "{script} $# $*" >>"$XM_TEST_LOG"\n')

    def test_xdg_open_and_gio_ask(self):
        """Its two ways: xdg-open reads the launcher itself (and no quotes in it),
        most programs go through GLib."""
        self.says("xm-open")
        link = "https://example.org/a?b=1&c=2"
        for desktop in ("xmonad", "xmonad:GNOME"):   # Claude is started with the second (xm-claude)
            for opener in (["xdg-open"], ["gio", "open"]):
                with self.subTest(desktop=desktop, opener=opener[0]):
                    self.sb.clear_calls()
                    self.sb.env["XDG_CURRENT_DESKTOP"] = desktop
                    self.sb.run(*opener, link)
                    wait_for(lambda: f"xm-open 1 {link}" in self.sb.calls(), what="xm-open")

    def test_ubuntu_s_own_session_keeps_its_browser(self):
        self.sb.env["XDG_CURRENT_DESKTOP"] = "ubuntu:GNOME"
        out = self.sb.run("gio", "mime", "x-scheme-handler/https").stdout
        self.assertIn("librewolf.desktop", out)
        self.assertNotIn("xm-open", out)

    def test_a_magnet_link_through_xdg_open(self):
        """Its launcher had a sh -c "...": xdg-open cut it at the spaces, and the
        shell found a quote without its end."""
        self.says("xm-transmission")
        self.sb.stub("transmission-gtk")
        self.sb.env["XDG_CURRENT_DESKTOP"] = "xmonad"
        self.sb.run("xdg-open", "magnet:?xt=urn:btih:1&dn=a")
        self.assertIn("xm-transmission 1 magnet:?xt=urn:btih:1&dn=a", self.sb.calls())

    def test_uninstalled_nothing_is_left(self):
        r = self.script("--uninstall", "--no-apt")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for path in (".config/xmonad-mimeapps.list", ".local/share/applications/xm-open.desktop", ".local/bin/xm-open"):
            self.assertFalse((self.sb.home / path).exists(), path)


if __name__ == "__main__":
    unittest.main()
