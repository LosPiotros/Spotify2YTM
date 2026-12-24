"""Simple step-by-step GUI (CustomTkinter): connect -> choose -> transfer -> review."""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import traceback
import time
import webbrowser
from tkinter import messagebox

import customtkinter as ctk

from . import __version__, backup, i18n, library_tools, scheduler
from .config import DB_PATH, EXPORT_DIR, LOG_PATH, Settings, launch_command, resource_path
from .db import DB, LIKED_TARGET
from .gui import parse_video_id
from .i18n import _, songs, tr
from .spotify_client import SpotifyClient
from .transfer import TransferEngine, public_searcher
from .youtube import make_backend

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- design tokens
BG = "#1E1726"  # aubergine - the room
RAIL = "#16101C"  # step rail
SURF = "#2A2133"  # panels
SURF_HI = "#3A2E46"  # hover / selected
TEXT = "#F3EDE4"  # warm paper white
MUTED = "#A99BB8"  # lilac grey
FAINT = "#6E6080"
AMBER = "#F2B544"  # cassette-label amber: the one accent
AMBER_HI = "#FFC960"
ON_AMBER = "#2A1A05"
OK = "#7CC9A0"
BAD = "#E8735A"

HEAD = "Bahnschrift SemiBold"
BODY = "Segoe UI Variable Text"


def steps() -> list[tuple[str, str]]:
    return [
        (_("Połącz konta"), _("Spotify i YouTube")),
        (_("Wybierz muzykę"), _("playlisty, polubione")),
        (_("Przenoszenie"), _("postęp na żywo")),
        (_("Do sprawdzenia"), _("niepewne dopasowania")),
    ]


def manual_help() -> dict[str, list[str]]:
    return {
        "Chrome, Edge, Brave, Opera": [
            _("Otwórz music.youtube.com i zaloguj się."),
            _("Naciśnij F12 i wybierz zakładkę Network."),
            _("W polu Filter wpisz: browse. Potem kliknij w YouTube Music „Biblioteka”."),
            _("Kliknij prawym przyciskiem pierwszy wiersz „browse” i wybierz Copy → Copy request headers."),
            _("Wklej poniżej i kliknij Połącz."),
        ],
        "Firefox": [
            _("Otwórz music.youtube.com i zaloguj się."),
            _("Naciśnij F12 i wybierz zakładkę Sieć (Network)."),
            _("W polu filtru wpisz: browse. Potem kliknij w YouTube Music „Biblioteka”."),
            _("Kliknij prawym przyciskiem wiersz POST „browse” i wybierz Kopiuj wartość → Kopiuj nagłówki żądania."),
            _("Wklej poniżej i kliknij Połącz."),
        ],
    }


def F(size: int, head: bool = False) -> ctk.CTkFont:
    return ctk.CTkFont(family=HEAD if head else BODY, size=size)


def _fit(text: str, px_per_char: int) -> int:
    """Minimum button width so longer translations are never clipped."""
    return len(text) * px_per_char + 40


def primary(master, text, command, **kw) -> ctk.CTkButton:
    opts = dict(
        fg_color=AMBER,
        hover_color=AMBER_HI,
        text_color=ON_AMBER,
        text_color_disabled="#8A7A9A",
        font=F(15, head=True),
        height=44,
        corner_radius=22,
    )
    opts.update(kw)
    opts["width"] = max(opts.get("width", 0), _fit(text, 10))
    if opts.get("state") == "disabled":
        opts["fg_color"] = SURF_HI
    return ctk.CTkButton(master, text=text, command=command, **opts)


def secondary(master, text, command, **kw) -> ctk.CTkButton:
    opts = dict(
        fg_color="transparent",
        hover_color=SURF_HI,
        border_width=1,
        border_color=MUTED,
        text_color=TEXT,
        font=F(13),
        height=36,
        corner_radius=18,
    )
    opts.update(kw)
    opts["width"] = max(opts.get("width", 0), _fit(text, 8))
    return ctk.CTkButton(master, text=text, command=command, **opts)


def link(master, text, command) -> ctk.CTkButton:
    return ctk.CTkButton(
        master,
        text=text,
        command=command,
        fg_color="transparent",
        hover_color=SURF,
        text_color=MUTED,
        font=F(12),
        height=22,
        width=10,
        anchor="w",
    )


def fmt_time(value: int | None, seconds: bool = False) -> str:
    if not value:
        return "?:??"
    s = int(value if seconds else value / 1000)
    return f"{s // 60}:{s % 60:02d}"


def video_kind(video_type: str) -> str:
    return {
        "MUSIC_VIDEO_TYPE_ATV": _("oficjalne audio"),
        "MUSIC_VIDEO_TYPE_OMV": _("oficjalny teledysk"),
        "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC": _("oficjalny teledysk"),
        "MUSIC_VIDEO_TYPE_UGC": _("film użytkownika"),
    }.get(video_type or "", video_type or "?")


class Wizard(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=BG)
        self.settings = Settings.load()
        i18n.set_language(self.settings.extra.get("language"))
        self.title("Spotify → YouTube Music")
        icon = resource_path("assets/icon.ico")
        if icon.exists():  # CustomTkinter sets its own icon after ~200 ms, so set ours after it
            self.after(300, lambda: self.iconbitmap(str(icon)))
        self.geometry("1080x720")
        self.minsize(920, 640)
        self.db = DB(DB_PATH)
        self.q: queue.Queue = queue.Queue()
        self.engine: TransferEngine | None = None
        self.worker: threading.Thread | None = None
        self.live: dict = {"stats": {}, "done": None}
        self.last_targets: list[dict] = []
        self.sel_playlists: set[str] = set()
        self.sel_special = {"liked": True, "albums": False, "artists": False}
        self.step = 0
        self.rev_idx = 0
        self.sp_name: str | None = None
        self.yt_name: str | None = None
        self._pl_loaded = False
        self._clients()
        self._layout()
        self.after(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.show(0)
        if self.spotify.connected:
            self.bg(lambda: self.spotify.me(), self._set_sp_name, quiet=True)
        if self.backend.connected:
            self.bg(self.backend.account_label, self._set_yt_name, quiet=True)

    # ------------------------------------------------------------ plumbing
    def _clients(self):
        self.spotify = SpotifyClient(self.settings.spotify_client_id, self.settings.spotify_redirect_port)
        self.backend = make_backend(self.settings.youtube_backend, self.db)

    def bg(self, fn, done=None, quiet: bool = False, fail=None):
        def run():
            try:
                self.q.put(("call", done, fn()))
            except Exception as exc:
                log.exception("task failed")
                self.q.put(("fail", fail, str(exc), quiet))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "call" and item[1]:
                    item[1](item[2])
                elif item[0] == "fail":
                    _k, fail, msg, quiet = item
                    if fail:
                        fail(msg)
                    elif not quiet:
                        self.toast(msg, BAD)
                elif item[0] == "event":
                    self._event(item[1])
        except queue.Empty:
            pass
        except Exception:
            log.error(traceback.format_exc())
        self.after(100, self._poll)

    def toast(self, msg: str, color: str = OK, ms: int = 6000):
        self.toast_lbl.configure(text=msg, text_color=color)
        if getattr(self, "_toast_job", None):
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(ms, lambda: self.toast_lbl.configure(text=""))

    # -------------------------------------------------------------- layout
    def _layout(self):
        for w in self.winfo_children():
            w.destroy()
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        rail = ctk.CTkFrame(self, fg_color=RAIL, corner_radius=0, width=256)
        rail.grid(row=0, column=0, sticky="nsw")
        rail.grid_propagate(False)
        rail.pack_propagate(False)
        ctk.CTkLabel(
            rail, text="Spotify\n→ YouTube Music", font=F(22, head=True), text_color=TEXT, justify="left", anchor="w"
        ).pack(anchor="w", padx=24, pady=(24, 22))
        self.step_btns = []
        for i, (title, sub) in enumerate(steps()):
            f = ctk.CTkFrame(rail, fg_color="transparent", corner_radius=12, cursor="hand2")
            f.pack(fill="x", padx=12, pady=3)
            # fixed-size round badge: a CTkLabel alone grows into a pill for wider glyphs like the check mark
            badge = ctk.CTkFrame(f, width=34, height=34, corner_radius=17, fg_color=SURF)
            badge.grid(row=0, column=0, rowspan=2, padx=(10, 12), pady=10)
            badge.grid_propagate(False)
            num = ctk.CTkLabel(
                badge,
                text=str(i + 1),
                width=1,
                height=1,
                corner_radius=0,
                font=F(15, head=True),
                fg_color="transparent",
                text_color=MUTED,
            )
            num.place(relx=0.5, rely=0.5, anchor="center")
            t = ctk.CTkLabel(f, text=title, font=F(14, head=True), text_color=TEXT, anchor="w")
            t.grid(row=0, column=1, sticky="sw")
            s = ctk.CTkLabel(f, text=sub, font=F(11), text_color=MUTED, anchor="w")
            s.grid(row=1, column=1, sticky="nw")
            for w in (f, badge, num, t, s):
                w.bind("<Button-1>", lambda e, n=i: self.show(n))
            self.step_btns.append((f, num, t, s))

        bottom = ctk.CTkFrame(rail, fg_color="transparent")
        bottom.pack(side="bottom", fill="x", padx=12, pady=(0, 12))
        ctk.CTkLabel(bottom, text=_("Więcej"), font=F(12, head=True), text_color=MUTED, anchor="w").pack(
            anchor="w", padx=12
        )
        for text, cmd in [
            (_("Kopia zapasowa (CSV / JSON)"), self.do_export),
            (_("Kopia bazy programu"), self.do_db_backup),
            (_("Porównaj biblioteki"), self.do_compare),
            (_("Statystyki"), self.do_stats),
            (_("Codzienna synchronizacja"), self.do_schedule),
            (_("Ustawienia"), self.open_settings),
            (_("Widok zaawansowany"), self.open_classic),
        ]:
            link(bottom, text, cmd).pack(anchor="w", padx=4)
        lang_row = ctk.CTkFrame(bottom, fg_color="transparent")
        lang_row.pack(fill="x", padx=8, pady=(10, 0))
        names = list(i18n.LANGS.values())
        lang = ctk.CTkOptionMenu(
            lang_row,
            values=names,
            command=self._set_language,
            width=150,
            height=28,
            fg_color=SURF,
            button_color=SURF_HI,
            button_hover_color=SURF_HI,
            text_color=TEXT,
            font=F(12),
            dropdown_font=F(12),
        )
        lang.set(i18n.LANGS[i18n.current()])
        lang.pack(side="left")
        ctk.CTkLabel(lang_row, text=f"v{__version__}", font=F(10), text_color=FAINT).pack(side="right", padx=6)

        right = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)
        self.content = ctk.CTkFrame(right, fg_color=BG, corner_radius=0)
        self.content.grid(row=0, column=0, sticky="nsew", padx=44, pady=(32, 8))
        self.toast_lbl = ctk.CTkLabel(
            right, text="", font=F(12), text_color=OK, anchor="w", wraplength=700, justify="left"
        )
        self.toast_lbl.grid(row=1, column=0, sticky="we", padx=44, pady=(0, 14))

    def _set_language(self, name: str):
        code = next(k for k, v in i18n.LANGS.items() if v == name)
        self.settings.extra["language"] = code
        self.settings.save()
        i18n.set_language(code)
        self._toast_job = None
        self._layout()
        self.show(self.step)

    def _rail_state(self):
        done = [
            self.spotify.connected and self.backend.connected,
            bool(self.last_targets) or bool(self.db.runs(1)),
            bool(self.live.get("done")),
            False,
        ]
        for i, (f, num, _t, _s) in enumerate(self.step_btns):
            active = i == self.step
            f.configure(fg_color=SURF if active else "transparent")
            if active:
                bg, fg, text = AMBER, ON_AMBER, str(i + 1)
            elif done[i]:
                bg, fg, text = SURF_HI, OK, "✓"
            else:
                bg, fg, text = SURF, MUTED, str(i + 1)
            num.master.configure(fg_color=bg)
            num.configure(text_color=fg, text=text)
        n = len(self.db.review_items(("review", "notfound")))
        self.step_btns[3][3].configure(text=tr("czeka: {n}", n=songs(n)) if n else _("niepewne dopasowania"))
        running = bool(self.worker and self.worker.is_alive())
        self.step_btns[2][3].configure(text=_("trwa…") if running else _("postęp na żywo"))

    def show(self, n: int):
        self.step = n
        for w in self.content.winfo_children():
            w.destroy()
        [self.view_connect, self.view_choose, self.view_transfer, self.view_review][n]()
        self._rail_state()

    def header(self, title: str, sub: str = ""):
        ctk.CTkLabel(self.content, text=title, font=F(30, head=True), text_color=TEXT, anchor="w").pack(anchor="w")
        if sub:
            ctk.CTkLabel(
                self.content, text=sub, font=F(13), text_color=MUTED, anchor="w", justify="left", wraplength=720
            ).pack(anchor="w", pady=(4, 20))

    # ============================================================ 1 CONNECT
    def view_connect(self):
        self.header(
            _("Połącz konta"),
            _(
                "Logujesz się na stronach Spotify i YouTube. Program nie zna Twoich "
                "haseł, a dane logowania są zaszyfrowane na tym komputerze."
            ),
        )
        if self.sp_name:
            sp_status = tr("Połączono jako {name}", name=self.sp_name)
        else:
            sp_status = _("Połączono") if self.spotify.connected else _("Skąd pobieramy muzykę")
        sp = self._service_panel("Spotify", self.spotify.connected, sp_status)
        row = ctk.CTkFrame(sp, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 16))
        if not self.settings.spotify_client_id:
            ctk.CTkLabel(
                row, text=_("Najpierw wklej Client ID swojej aplikacji Spotify:"), font=F(12), text_color=MUTED
            ).pack(anchor="w")
            e = ctk.CTkEntry(row, width=360, placeholder_text="Client ID", fg_color=BG, border_color=SURF_HI)
            e.pack(side="left", pady=6)
            secondary(row, _("Zapisz"), lambda: self._save_client_id(e.get())).pack(side="left", padx=8)
            link(row, _("Jak go zdobyć?"), lambda: webbrowser.open("https://developer.spotify.com/dashboard")).pack(
                side="left"
            )
        elif self.spotify.connected:
            secondary(row, _("Rozłącz"), self._sp_disconnect).pack(side="left")
        else:
            primary(row, _("Połącz Spotify"), self.connect_spotify, width=220).pack(side="left")

        if self.backend.connected:
            yt_status = tr("Połączono: {name}", name=self.yt_name) if self.yt_name else _("Połączono")
        else:
            yt_status = _("Dokąd przenosimy muzykę")
        yt = self._service_panel("YouTube Music", self.backend.connected, yt_status)
        row = ctk.CTkFrame(yt, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=(0, 16))
        if self.backend.connected:
            secondary(row, _("Rozłącz"), self._yt_disconnect).pack(side="left")
        elif self.backend.name == "dataapi":
            primary(row, _("Połącz kontem Google"), self.connect_google, width=240).pack(side="left")
        else:
            from .youtube.browser_session import any_firefox_installed

            if any_firefox_installed():
                primary(row, _("Połącz przez Firefox"), self.connect_firefox, width=240).pack(side="left")
                ctk.CTkLabel(
                    row,
                    text=_("jedno kliknięcie, jeśli YouTube jest zalogowany w Firefoksie"),
                    font=F(11),
                    text_color=MUTED,
                ).pack(side="left", padx=12)
                link(yt, _("Używasz Chrome, Edge lub innej przeglądarki?"), self.manual_youtube).pack(
                    anchor="w", padx=14, pady=(0, 12)
                )
            else:
                primary(row, _("Połącz YouTube Music"), self.manual_youtube, width=240).pack(side="left")

        nxt = ctk.CTkFrame(self.content, fg_color="transparent")
        nxt.pack(fill="x", pady=24)
        ready = self.spotify.connected and self.backend.connected
        primary(
            nxt, _("Dalej: wybierz muzykę"), lambda: self.show(1), width=260, state="normal" if ready else "disabled"
        ).pack(side="left")
        if not ready:
            ctk.CTkLabel(nxt, text=_("Połącz oba konta, żeby przejść dalej."), font=F(12), text_color=MUTED).pack(
                side="left", padx=14
            )

    def _service_panel(self, name: str, ok: bool, status: str) -> ctk.CTkFrame:
        p = ctk.CTkFrame(self.content, fg_color=SURF, corner_radius=16)
        p.pack(fill="x", pady=8)
        top = ctk.CTkFrame(p, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(16, 10))
        ctk.CTkLabel(top, text="●", font=F(16), text_color=OK if ok else "#5E5168").pack(side="left")
        ctk.CTkLabel(top, text=name, font=F(19, head=True), text_color=TEXT).pack(side="left", padx=8)
        ctk.CTkLabel(top, text=status, font=F(12), text_color=OK if ok else MUTED).pack(side="left", padx=6)
        return p

    def _save_client_id(self, cid: str):
        cid = cid.strip()
        if len(cid) != 32:
            self.toast(_("Client ID ma 32 znaki. Skopiuj go z Spotify Dashboard → Twoja aplikacja → Settings."), BAD)
            return
        self.settings.spotify_client_id = cid
        self.settings.save()
        self._clients()
        self.show(0)

    def _set_sp_name(self, me: dict):
        self.sp_name = me.get("display_name") or me.get("id")
        if self.step == 0:
            self.show(0)

    def _set_yt_name(self, name: str):
        self.yt_name = name
        if self.step == 0:
            self.show(0)

    def connect_spotify(self):
        self.toast(_("Otworzyłem stronę Spotify w przeglądarce. Kliknij tam „Zgadzam się”."), AMBER, 15000)

        def fail(msg):
            hint = ""
            if "redirect" in msg.lower():
                hint = " " + tr(
                    "Sprawdź w Spotify Dashboard, czy Redirect URI to dokładnie {uri}",
                    uri=f"http://127.0.0.1:{self.settings.spotify_redirect_port}/callback",
                )
            self.toast(tr("Nie udało się połączyć ze Spotify: {msg}", msg=msg) + hint, BAD, 15000)

        self.bg(
            self.spotify.authorize, lambda me: (self._set_sp_name(me), self.toast(_("Spotify połączone."))), fail=fail
        )

    def _sp_disconnect(self):
        self.spotify.disconnect()
        self.sp_name = None
        self.show(0)

    def _yt_disconnect(self):
        self.backend.disconnect()
        self.yt_name = None
        self.show(0)

    def _yt_ok(self, name: str):
        self.yt_name = name
        self.toast(_("YouTube Music połączone."))
        self.show(0)

    def connect_firefox(self):
        self.toast(_("Szukam zalogowanej sesji YouTube w Firefoksie…"), AMBER)
        self.bg(self.backend.connect_from_firefox, self._yt_ok, fail=lambda m: self.toast(m, BAD, 15000))

    def connect_google(self):
        self.toast(_("Zaloguj się kontem Google w otwartej karcie przeglądarki."), AMBER, 15000)
        self.bg(self.backend.authorize, self._yt_ok, fail=lambda m: self.toast(m, BAD, 15000))

    def manual_youtube(self):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title(_("Połącz YouTube Music ręcznie"))
        win.geometry("780x660")
        win.transient(self)
        win.after(100, win.lift)
        ctk.CTkLabel(win, text=_("Połącz YouTube Music ręcznie"), font=F(22, head=True), text_color=TEXT).pack(
            anchor="w", padx=24, pady=(20, 4)
        )
        ctk.CTkLabel(
            win, text=_("Działa w każdej przeglądarce. Wystarczy zrobić to raz."), font=F(12), text_color=MUTED
        ).pack(anchor="w", padx=24)
        helps = manual_help()
        choice = ctk.StringVar(value=list(helps)[0])
        steps_box = ctk.CTkFrame(win, fg_color=SURF, corner_radius=14)

        def render(*_a):
            for w in steps_box.winfo_children():
                w.destroy()
            for i, s in enumerate(helps[choice.get()], 1):
                r = ctk.CTkFrame(steps_box, fg_color="transparent")
                r.pack(fill="x", padx=16, pady=4)
                ctk.CTkLabel(
                    r,
                    text=str(i),
                    width=26,
                    height=26,
                    corner_radius=13,
                    fg_color=SURF_HI,
                    text_color=AMBER,
                    font=F(12, head=True),
                ).pack(side="left", anchor="n")
                ctk.CTkLabel(r, text=s, font=F(13), text_color=TEXT, wraplength=620, justify="left", anchor="w").pack(
                    side="left", padx=10, fill="x"
                )

        ctk.CTkSegmentedButton(
            win,
            values=list(helps),
            variable=choice,
            command=render,
            selected_color=AMBER,
            selected_hover_color=AMBER_HI,
            text_color=TEXT,
            unselected_color=SURF,
            font=F(12),
        ).pack(anchor="w", padx=24, pady=12)
        steps_box.pack(fill="x", padx=24)
        render()
        secondary(win, _("Otwórz music.youtube.com"), lambda: webbrowser.open("https://music.youtube.com")).pack(
            anchor="w", padx=24, pady=(10, 0)
        )
        box = ctk.CTkTextbox(win, height=150, fg_color=SURF, text_color=TEXT, font=("Consolas", 10))
        box.pack(fill="both", expand=True, padx=24, pady=10)
        status = ctk.CTkLabel(win, text="", font=F(12), text_color=BAD, wraplength=720)
        status.pack(anchor="w", padx=24)

        def go():
            raw = box.get("1.0", "end")
            status.configure(text=_("Sprawdzam…"), text_color=AMBER)
            self.bg(
                lambda: self.backend.connect_with_headers(raw),
                lambda n: (win.destroy(), self._yt_ok(n)),
                fail=lambda m: status.configure(text=m, text_color=BAD),
            )

        primary(win, _("Połącz"), go, width=200).pack(pady=(4, 18))

    # ============================================================= 2 CHOOSE
    def view_choose(self):
        self.header(
            _("Co przenieść?"),
            _(
                "Zaznacz, co ma trafić na YouTube Music. Możesz to robić wiele razy: "
                "program nie doda niczego podwójnie."
            ),
        )
        if not self.spotify.connected:
            self._empty(_("Najpierw połącz Spotify."), _("Połącz konta"), lambda: self.show(0))
            return
        top = ctk.CTkFrame(self.content, fg_color="transparent")
        top.pack(fill="x")
        liked_n = len(self.db.kv_get("liked_ids", []))
        for key, text in [
            ("liked", _("Polubione utwory") + (f" ({liked_n})" if liked_n else "")),
            ("albums", _("Zapisane albumy")),
            ("artists", _("Obserwowani wykonawcy")),
        ]:
            v = ctk.BooleanVar(value=self.sel_special[key])
            sw = ctk.CTkSwitch(
                top,
                text=text,
                variable=v,
                font=F(14),
                text_color=TEXT,
                progress_color=AMBER,
                button_color=TEXT,
                button_hover_color=AMBER_HI,
                command=lambda k=key, var=v: (self.sel_special.__setitem__(k, var.get()), self._update_go()),
            )
            sw.pack(side="left", padx=(0, 26), pady=(0, 14))
            if key == "albums" and not self.backend.supports_albums:
                self.sel_special["albums"] = False
                v.set(False)
                sw.configure(state="disabled", text=_("Zapisane albumy (niedostępne w oficjalnym API)"))

        bar = ctk.CTkFrame(self.content, fg_color="transparent")
        bar.pack(fill="x", pady=(4, 6))
        ctk.CTkLabel(bar, text=_("Playlisty"), font=F(18, head=True), text_color=TEXT).pack(side="left")
        self.pl_count_lbl = ctk.CTkLabel(bar, text="", font=F(12), text_color=MUTED)
        self.pl_count_lbl.pack(side="left", padx=10)
        self.search_ent = ctk.CTkEntry(
            bar, placeholder_text=_("Szukaj playlisty"), width=220, fg_color=SURF, border_color=SURF_HI
        )
        self.search_ent.pack(side="right")
        self.search_ent.bind("<KeyRelease>", lambda e: self._filter_list())
        link(bar, _("Odznacz"), lambda: self._check_all(False)).pack(side="right", padx=6)
        link(bar, _("Zaznacz wszystkie"), lambda: self._check_all(True)).pack(side="right")
        link(bar, _("Odśwież"), self._refresh_playlists).pack(side="right", padx=6)

        self.pl_frame = ctk.CTkScrollableFrame(
            self.content, fg_color=SURF, corner_radius=16, scrollbar_button_color=SURF_HI
        )
        self.pl_frame.pack(fill="both", expand=True)
        self.pl_rows: dict[str, tuple] = {}

        foot = ctk.CTkFrame(self.content, fg_color="transparent")
        foot.pack(fill="x", pady=(14, 0))
        self.go_btn = primary(foot, _("Przenieś"), lambda: self.start("transfer"), width=300)
        self.go_btn.pack(side="left")
        secondary(foot, _("Tylko sprawdź dopasowania"), lambda: self.start("match")).pack(side="left", padx=12)
        # own line: next to the (translated, growing) buttons it was cut off in longer languages
        ctk.CTkLabel(
            self.content, text=_("sprawdzenie niczego nie zapisuje na YouTube"), font=F(11), text_color=MUTED
        ).pack(anchor="e", pady=(4, 0))

        rows = self.db._q("SELECT * FROM playlists ORDER BY name COLLATE NOCASE")
        if rows:
            self._fill_list(rows)
        if not rows or not self._pl_loaded:
            self._refresh_playlists()
        self._update_go()

    def _refresh_playlists(self):
        if getattr(self, "pl_count_lbl", None) is not None and self.pl_count_lbl.winfo_exists():
            self.pl_count_lbl.configure(text=_("wczytuję ze Spotify…"))

        def work():
            pls = self.spotify.playlists()
            self.db.upsert_playlists(pls)
            return pls

        def done(pls):
            self._pl_loaded = True
            self._mine = {p.spotify_id for p in pls if p.owned_by_me}
            if self.step == 1:
                self._fill_list(self.db._q("SELECT * FROM playlists ORDER BY name COLLATE NOCASE"))

        self.bg(work, done)

    def _fill_list(self, rows):
        for w in self.pl_frame.winfo_children():
            w.destroy()
        self.pl_rows = {}
        mine = getattr(self, "_mine", None)
        for r in rows:
            pid = r["spotify_id"]
            f = ctk.CTkFrame(self.pl_frame, fg_color="transparent")
            v = ctk.BooleanVar(value=pid in self.sel_playlists)
            ctk.CTkCheckBox(
                f,
                text=r["name"],
                variable=v,
                font=F(13),
                text_color=TEXT,
                fg_color=AMBER,
                hover_color=AMBER_HI,
                checkmark_color=ON_AMBER,
                border_color=MUTED,
                command=lambda p=pid, var=v: self._toggle(p, var.get()),
            ).pack(side="left", padx=10, pady=5)
            info = songs(r["total"] or 0)
            if mine is not None and pid not in mine:
                info += ", " + _("obserwowana")
            if r["yt_playlist_id"]:
                info += ", " + _("już na YouTube")
            ctk.CTkLabel(f, text=info, font=F(12), text_color=OK if r["yt_playlist_id"] else MUTED).pack(
                side="right", padx=14
            )
            if r["last_error"]:
                ctk.CTkLabel(f, text=_("nie da się odczytać"), font=F(11), text_color=BAD).pack(side="right")
            self.pl_rows[pid] = (f, v, (r["name"] or "").lower())
        self._filter_list()
        self.pl_count_lbl.configure(text=tr("{n} na Twoim koncie", n=len(rows)))

    def _query(self) -> str:
        e = getattr(self, "search_ent", None)
        return e.get().lower().strip() if e is not None and e.winfo_exists() else ""

    def _filter_list(self):
        q = self._query()
        for f, _v, _n in self.pl_rows.values():
            f.pack_forget()
        for f, _v, name in self.pl_rows.values():
            if not q or q in name:
                f.pack(fill="x")

    def _toggle(self, pid, on):
        (self.sel_playlists.add if on else self.sel_playlists.discard)(pid)
        self._update_go()

    def _check_all(self, on: bool):
        q = self._query()
        for pid, (_f, v, name) in self.pl_rows.items():
            if not q or q in name:
                v.set(on)
                self._toggle(pid, on)

    def _update_go(self):
        if getattr(self, "go_btn", None) is None or not self.go_btn.winfo_exists():
            return
        n = len(self.sel_playlists)
        parts = []
        if n:
            parts.append(tr("playlisty: {n}", n=n))
        if self.sel_special["liked"]:
            parts.append(_("polubione"))
        if self.sel_special["albums"]:
            parts.append(_("albumy"))
        if self.sel_special["artists"]:
            parts.append(_("wykonawców"))
        self.go_btn.configure(
            text=tr("Przenieś {what}", what=" + ".join(parts)) if parts else _("Zaznacz coś do przeniesienia"),
            state="normal" if parts else "disabled",
            fg_color=AMBER if parts else SURF_HI,
        )

    def _targets(self) -> list[dict]:
        names = {r["spotify_id"]: r["name"] for r in self.db._q("SELECT spotify_id, name FROM playlists")}
        t = [
            {"kind": "playlist", "id": p, "name": names.get(p, p)}
            for p in sorted(self.sel_playlists, key=lambda x: names.get(x, ""))
        ]
        for k in ("liked", "albums", "artists"):
            if self.sel_special[k]:
                t.append({"kind": k, "name": k})
        return t

    # =========================================================== 3 TRANSFER
    def start(self, mode: str, targets: list[dict] | None = None, rematch: bool = False):
        if self.worker and self.worker.is_alive():
            self.show(2)
            return
        targets = targets if targets is not None else self._targets()
        if mode != "transfer":
            targets = [t for t in targets if t["kind"] in ("playlist", "liked")]
        if not targets:
            self.toast(_("Zaznacz coś do przeniesienia."), BAD)
            return
        if mode == "transfer" and not self.backend.connected:
            self.toast(_("Najpierw połącz YouTube Music."), BAD)
            self.show(0)
            return
        self.last_targets = targets
        self.live = {
            "stats": {},
            "phase": _("Przygotowuję…"),
            "label": "",
            "cur": 0,
            "total": 0,
            "done": None,
            "mode": mode,
            "log": [],
        }
        self.engine = TransferEngine(
            self.settings, self.db, self.spotify, self.backend, emit=lambda e: self.q.put(("event", e))
        )
        eng = self.engine
        self.worker = threading.Thread(target=lambda: eng.run(targets, mode, rematch), daemon=True)
        self.worker.start()
        self.show(2)

    def _event(self, e: dict):
        t, L = e["type"], self.live
        if t == "progress":
            L.update(phase=e["phase"], label=e.get("label", ""), cur=e.get("current") or 0, total=e.get("total") or 0)
        elif t == "stats":
            L["stats"] = e["stats"]
        elif t == "log" and e.get("level") in ("warn", "error"):
            L.setdefault("log", []).append(e["msg"])
        elif t == "done":
            L["done"] = e["summary"]
            if self.step != 2:
                self.toast(tr("Gotowe: przeniesiono {n}.", n=songs(e["summary"].get("added", 0))))
            self._rail_state()
            if self.step == 2:
                self.show(2)
            return
        if self.step == 2:
            self._refresh_transfer()

    def view_transfer(self):
        L = self.live
        if not L.get("mode"):
            self.header(_("Przenoszenie"), _("Tu zobaczysz postęp, gdy zaczniesz przenosić muzykę."))
            self._empty(_("Nic jeszcze nie przenosisz."), _("Wybierz muzykę"), lambda: self.show(1))
            return
        done = L.get("done")
        match_only = L.get("mode") != "transfer"
        if done:
            title = {
                "ok": _("Gotowe"),
                "stopped": _("Zatrzymano"),
                "quota": _("Dzienny limit wyczerpany"),
                "error": _("Przerwano przez błąd"),
            }[done["result"]]
        else:
            title = _("Sprawdzam dopasowania") if match_only else _("Przenoszę muzykę")
        self.header(title)
        big = ctk.CTkFrame(self.content, fg_color="transparent")
        big.pack(fill="x", pady=(10, 0))
        self.counter_lbl = ctk.CTkLabel(big, text="0", font=ctk.CTkFont(family=HEAD, size=96), text_color=AMBER)
        self.counter_lbl.pack(side="left")
        self.counter_sub = ctk.CTkLabel(
            big, text="", font=F(16, head=True), text_color=TEXT, justify="left", anchor="w", wraplength=260
        )
        self.counter_sub.pack(side="left", padx=18, pady=(30, 0))
        self.phase_lbl = ctk.CTkLabel(
            self.content, text="", font=F(13), text_color=MUTED, anchor="w", wraplength=720, justify="left"
        )
        self.phase_lbl.pack(anchor="w", pady=(8, 6))
        self.pbar = ctk.CTkProgressBar(self.content, height=10, corner_radius=5, fg_color=SURF, progress_color=AMBER)
        self.pbar.pack(fill="x")
        self.pbar.set(0)
        grid = ctk.CTkFrame(self.content, fg_color=SURF, corner_radius=16)
        grid.pack(fill="x", pady=20)
        self.stat_lbls = {}
        keys = [
            ("tracks", _("utworów na Spotify")),
            ("matched", _("dopasowanych pewnie")),
            ("already_present", _("już było na YouTube")),
            ("review", _("do sprawdzenia")),
            ("notfound", _("nie znaleziono")),
        ]
        for i, (k, label) in enumerate(keys):
            c = ctk.CTkFrame(grid, fg_color="transparent")
            c.grid(row=0, column=i, padx=18, pady=14, sticky="w")
            grid.grid_columnconfigure(i, weight=1)
            n = ctk.CTkLabel(c, text="0", font=F(24, head=True), text_color=BAD if k == "notfound" else TEXT)
            n.pack(anchor="w")
            ctk.CTkLabel(c, text=label, font=F(11), text_color=MUTED).pack(anchor="w")
            self.stat_lbls[k] = n
        btns = ctk.CTkFrame(self.content, fg_color="transparent")
        btns.pack(fill="x")
        if not done:
            self.pause_btn = secondary(btns, _("Wstrzymaj"), self._pause, width=140)
            self.pause_btn.pack(side="left")
            secondary(btns, _("Zatrzymaj"), self._stop, width=140).pack(side="left", padx=10)
            ctk.CTkLabel(
                btns,
                text=_("Postęp jest zapisywany na bieżąco. Możesz zamknąć program i dokończyć później."),
                font=F(11),
                text_color=MUTED,
                wraplength=420,
                justify="left",
            ).pack(side="left", padx=8)
        else:
            pending = len(self.db.review_items(("review", "notfound")))
            if done["result"] == "quota":
                msg = _(
                    "Limit oficjalnego API YouTube na dziś się skończył. Uruchom transfer jutro, "
                    "a program dokończy od tego miejsca."
                )
            elif done["result"] in ("stopped", "error"):
                msg = _("Kliknij „Wznów”, a program dokończy od miejsca, w którym przerwał.")
            elif pending:
                msg = tr(
                    "Czeka na Twoją decyzję: {n}. Zajmie to chwilę, a potem dopiszę je na właściwe miejsca.",
                    n=songs(pending),
                )
            else:
                msg = _("Wszystko przeniesione. Otwórz YouTube Music, żeby zobaczyć efekt.")
            ctk.CTkLabel(btns, text=msg, font=F(13), text_color=TEXT, wraplength=720, justify="left").pack(
                anchor="w", pady=(0, 12)
            )
            row = ctk.CTkFrame(btns, fg_color="transparent")
            row.pack(anchor="w")
            if done["result"] in ("stopped", "error", "quota"):
                primary(row, _("Wznów"), lambda: self.start(L["mode"], self.last_targets), width=180).pack(side="left")
            elif pending:
                primary(row, tr("Sprawdź: {n}", n=songs(pending)), lambda: self.show(3), width=260).pack(side="left")
            if match_only and done["result"] == "ok":
                secondary(row, _("Teraz przenieś na YouTube"), lambda: self.start("transfer", self.last_targets)).pack(
                    side="left", padx=10
                )
            secondary(
                row, _("Otwórz YouTube Music"), lambda: webbrowser.open("https://music.youtube.com/library/playlists")
            ).pack(side="left", padx=10)
            if L.get("log"):
                link(
                    btns,
                    tr("Pokaż problemy ({n})", n=len(L["log"])),
                    lambda: self._textwin(_("Problemy"), "\n".join(L["log"])),
                ).pack(anchor="w", pady=8)
        self._refresh_transfer()

    def _refresh_transfer(self):
        if getattr(self, "counter_lbl", None) is None or not self.counter_lbl.winfo_exists():
            return
        L, st = self.live, self.live.get("stats", {})
        if L.get("mode") != "transfer":
            self.counter_lbl.configure(text=f"{st.get('matched', 0):,}".replace(",", " "))
            self.counter_sub.configure(text=_("utworów dopasowanych"))
        else:
            self.counter_lbl.configure(text=f"{st.get('added', 0):,}".replace(",", " "))
            self.counter_sub.configure(text=_("utworów przeniesionych"))
        if not L.get("done"):
            txt = L.get("phase", "")
            if L.get("total"):
                txt += "   " + tr("{cur} z {total}", cur=L["cur"], total=L["total"])
            if L.get("label"):
                txt += f"\n{L['label']}"
            if self.engine and self.engine.paused:
                txt = _("Wstrzymane. Kliknij „Wznów”, żeby kontynuować.")
            self.phase_lbl.configure(text=txt)
            if L.get("total"):
                if self.pbar.cget("mode") != "determinate":
                    self.pbar.stop()
                    self.pbar.configure(mode="determinate")
                self.pbar.set(L["cur"] / max(1, L["total"]))
            elif self.pbar.cget("mode") != "indeterminate":
                self.pbar.configure(mode="indeterminate")
                self.pbar.start()
        else:
            self.pbar.stop()
            self.pbar.configure(mode="determinate")
            self.pbar.set(1)
            d = L["done"]
            secs = d.get("seconds", 0)
            txt = tr("Czas: {m} min {s} s", m=secs // 60, s=secs % 60)
            if d.get("playlists_created"):
                txt += ", " + tr("utworzone playlisty: {n}", n=d["playlists_created"])
            if d.get("duplicates"):
                txt += ", " + tr("pominięte duplikaty: {n}", n=d["duplicates"])
            self.phase_lbl.configure(text=txt)
        for k, lbl in self.stat_lbls.items():
            lbl.configure(text=str(st.get(k, 0)))

    def _pause(self):
        if not self.engine:
            return
        if self.engine.paused:
            self.engine.resume()
            self.pause_btn.configure(text=_("Wstrzymaj"))
        else:
            self.engine.pause()
            self.pause_btn.configure(text=_("Wznów"))
        self._refresh_transfer()

    def _stop(self):
        if self.engine:
            self.engine.stop()
            self.phase_lbl.configure(text=_("Zatrzymuję po bieżącej operacji…"))

    # ============================================================= 4 REVIEW
    def view_review(self):
        items = self.db.review_items(("review", "notfound"))
        if not items:
            self.header(_("Do sprawdzenia"), _("Tu trafiają utwory, których program nie był pewien."))
            pending_add = self._accepted_not_written()
            if pending_add:
                self._empty(
                    tr("Wszystko sprawdzone. Zatwierdzone utwory czekają na dopisanie: {n}.", n=pending_add),
                    _("Dopisz zatwierdzone utwory"),
                    self._apply_review,
                )
            else:
                self._empty(_("Nie ma nic do sprawdzenia."), _("Wybierz muzykę"), lambda: self.show(1))
            return
        idx = min(self.rev_idx, len(items) - 1)
        self.rev_idx = idx
        sid = items[idx]["spotify_id"]
        t = self.db.track(sid)
        top = ctk.CTkFrame(self.content, fg_color="transparent")
        top.pack(fill="x")
        ctk.CTkLabel(top, text=_("Do sprawdzenia"), font=F(30, head=True), text_color=TEXT).pack(side="left")
        ctk.CTkLabel(
            top, text=tr("{cur} z {total}", cur=idx + 1, total=len(items)), font=F(16, head=True), text_color=AMBER
        ).pack(side="left", padx=16, pady=(8, 0))
        link(top, _("Zatwierdź hurtem wszystkie z pewnością od 70%"), self._bulk).pack(side="right")

        card = ctk.CTkFrame(self.content, fg_color=SURF, corner_radius=16)
        card.pack(fill="x", pady=(16, 10))
        ctk.CTkLabel(card, text=_("Na Spotify"), font=F(11), text_color=MUTED).pack(anchor="w", padx=20, pady=(14, 0))
        ctk.CTkLabel(
            card,
            text=t.name if t else "?",
            font=F(22, head=True),
            text_color=TEXT,
            anchor="w",
            wraplength=720,
            justify="left",
        ).pack(anchor="w", padx=20)
        meta = f"{', '.join(t.artists)}   {_('album')} {t.album}   {fmt_time(t.duration_ms)}" if t else ""
        ctk.CTkLabel(card, text=meta, font=F(13), text_color=MUTED, anchor="w", wraplength=720, justify="left").pack(
            anchor="w", padx=20, pady=(0, 14)
        )

        ctk.CTkLabel(
            self.content, text=_("Który to ten utwór na YouTube Music?"), font=F(15, head=True), text_color=TEXT
        ).pack(anchor="w", pady=(6, 6))
        cands = self.db.candidates(sid)
        self.cand_var = ctk.StringVar(value=cands[0].video_id if cands else "")
        lst = ctk.CTkScrollableFrame(
            self.content, fg_color=SURF, corner_radius=16, height=190, scrollbar_button_color=SURF_HI
        )
        lst.pack(fill="both", expand=True)
        if not cands:
            ctk.CTkLabel(
                lst, text=_("Brak wyników. Spróbuj wyszukać inaczej poniżej."), font=F(13), text_color=MUTED
            ).pack(pady=20)
        for c in cands[:8]:
            row = ctk.CTkFrame(lst, fg_color="transparent")
            row.pack(fill="x", pady=2)
            ctk.CTkRadioButton(
                row,
                text="",
                variable=self.cand_var,
                value=c.video_id,
                width=24,
                fg_color=AMBER,
                hover_color=AMBER_HI,
                border_color=MUTED,
            ).pack(side="left", padx=(10, 0))
            txt = ctk.CTkFrame(row, fg_color="transparent")
            txt.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(txt, text=c.title, font=F(13), text_color=TEXT, anchor="w").pack(anchor="w")
            ctk.CTkLabel(
                txt,
                text=f"{', '.join(c.artists[:2])}   {video_kind(c.video_type)}   {fmt_time(c.duration_s, True)}",
                font=F(11),
                text_color=MUTED,
                anchor="w",
            ).pack(anchor="w")
            conf_color = OK if c.score >= 70 else AMBER if c.score >= 50 else BAD
            ctk.CTkLabel(
                row,
                text=tr("pewność {n}%", n=f"{c.score:.0f}"),
                font=F(12, head=True),
                text_color=conf_color,
                width=110,
            ).pack(side="right", padx=6)
            secondary(
                row,
                _("Odsłuchaj"),
                lambda v=c.video_id: webbrowser.open(f"https://music.youtube.com/watch?v={v}"),
                width=96,
                height=28,
            ).pack(side="right", padx=4)

        acts = ctk.CTkFrame(self.content, fg_color="transparent")
        acts.pack(fill="x", pady=(12, 4))
        primary(
            acts,
            _("Zatwierdź wybrany"),
            lambda: self._decide(sid, "accept"),
            width=220,
            state="normal" if cands else "disabled",
        ).pack(side="left")
        secondary(acts, _("Pomiń ten utwór"), lambda: self._decide(sid, "reject"), width=150).pack(side="left", padx=10)
        secondary(acts, _("Później"), lambda: self._decide(sid, "skip"), width=100).pack(side="left")
        more = ctk.CTkFrame(self.content, fg_color="transparent")
        more.pack(fill="x", pady=(6, 0))
        q = ctk.CTkEntry(
            more,
            width=300,
            fg_color=SURF,
            border_color=SURF_HI,
            placeholder_text=_("Szukaj inaczej, np. wykonawca + tytuł"),
        )
        if t:
            q.insert(0, f"{t.primary_artist} {t.name}")
        q.pack(side="left")
        secondary(more, _("Szukaj"), lambda: self._custom_search(sid, q.get()), width=90).pack(side="left", padx=6)
        more2 = ctk.CTkFrame(self.content, fg_color="transparent")
        more2.pack(fill="x", pady=(6, 0))
        u = ctk.CTkEntry(
            more2, width=300, fg_color=SURF, border_color=SURF_HI, placeholder_text=_("albo wklej link YouTube")
        )
        u.pack(side="left")
        secondary(more2, _("Użyj linku"), lambda: self._use_link(sid, u.get()), width=90).pack(side="left", padx=6)

    def _decide(self, sid: str, action: str):
        if action == "accept":
            vid = self.cand_var.get()
            c = next((c for c in self.db.candidates(sid) if c.video_id == vid), None)
            self.db.set_match(sid, "manual", vid, c.score if c else 100)
        elif action == "reject":
            m = self.db.get_match(sid)
            self.db.set_match(sid, "rejected", None, m["score"] if m else 0)
        else:
            self.rev_idx += 1
            if self.rev_idx >= len(self.db.review_items(("review", "notfound"))):
                self.rev_idx = 0
        self.show(3)

    def _use_link(self, sid, text):
        vid = parse_video_id(text)
        if not vid:
            self.toast(
                _("To nie wygląda na link YouTube. Wklej adres utworu z music.youtube.com lub youtube.com."), BAD
            )
            return
        self.db.set_match(sid, "manual", vid, 100)
        self.show(3)

    def _custom_search(self, sid, query):
        t = self.db.track(sid)
        if not t or not query.strip():
            return
        self.toast(_("Szukam…"), AMBER)

        def work():
            from .matcher import Matcher

            m = Matcher(public_searcher(), self.settings.auto_accept_score, self.settings.review_score)
            _st, cands = m.match(t, custom_query=query.strip())
            old = {c.video_id: c for c in self.db.candidates(sid)}
            new_ids = {c.video_id for c in cands}
            for c in cands:
                old[c.video_id] = c
            merged = sorted(old.values(), key=lambda c: (c.video_id not in new_ids, -c.score))[:12]
            cur = self.db.get_match(sid)
            self.db.set_match(sid, cur["status"] if cur else "review", None, merged[0].score if merged else 0, merged)
            return len(cands)

        self.bg(work, lambda n: (self.toast(tr("Znaleziono wyników: {n}.", n=n)), self.show(3)))

    def _bulk(self):
        n = 0
        for r in self.db.review_items(("review",)):
            cands = json.loads(r["candidates"] or "[]")
            if cands and cands[0]["score"] >= 70:
                self.db.set_match(r["spotify_id"], "manual", cands[0]["video_id"], cands[0]["score"])
                n += 1
        self.toast(tr("Zatwierdzono: {n} (pewność od 70%).", n=songs(n)))
        self.show(3)

    def _accepted_not_written(self) -> int:
        rows = self.db._q("""SELECT COUNT(*) n FROM matches m WHERE m.status='manual'
                             AND NOT EXISTS (SELECT 1 FROM written w WHERE w.video_id=m.video_id)""")
        return rows[0]["n"]

    def _apply_review(self):
        targets = self.last_targets
        if not targets:
            targets = [
                {"kind": "playlist", "id": r["spotify_id"], "name": r["name"]}
                for r in self.db._q("SELECT spotify_id, name FROM playlists WHERE yt_playlist_id IS NOT NULL")
            ]
            if self.db.written_ids(LIKED_TARGET) or self.db.kv_get("liked_ids"):
                targets.append({"kind": "liked", "name": "liked"})
        self.start("transfer", [t for t in targets if t["kind"] in ("playlist", "liked")])

    # ================================================================ misc
    def _empty(self, text: str, action: str, cmd):
        box = ctk.CTkFrame(self.content, fg_color=SURF, corner_radius=16)
        box.pack(fill="x", pady=10)
        ctk.CTkLabel(box, text=text, font=F(15), text_color=TEXT, wraplength=680, justify="left").pack(
            anchor="w", padx=24, pady=(20, 12)
        )
        primary(box, action, cmd, width=280).pack(anchor="w", padx=24, pady=(0, 20))

    def _textwin(self, title: str, text: str):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title(title)
        win.geometry("900x600")
        win.after(100, win.lift)
        box = ctk.CTkTextbox(win, fg_color=SURF, text_color=TEXT, font=("Consolas", 11), wrap="none")
        box.pack(fill="both", expand=True, padx=16, pady=16)
        box.insert("1.0", text)
        box.configure(state="disabled")

    def do_export(self):
        self.toast(_("Tworzę kopię zapasową…"), AMBER)

        def done(paths):
            self.toast(tr("Zapisano kopię: {name} (+ CSV).", name=paths[0].name))
            os.startfile(EXPORT_DIR)

        self.bg(lambda: library_tools.export(self.db), done)

    def _transfer_running(self) -> bool:
        return bool(self.worker and self.worker.is_alive())

    def do_db_backup(self):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title(_("Kopia bazy programu"))
        win.geometry("700x520")
        win.transient(self)
        win.after(100, win.lift)
        ctk.CTkLabel(win, text=_("Kopia bazy programu"), font=F(22, head=True), text_color=TEXT).pack(
            anchor="w", padx=24, pady=(20, 6)
        )
        ctk.CTkLabel(
            win,
            text=_(
                "Baza zawiera pobraną bibliotekę, Twoje decyzje z weryfikacji i informację, co już przeniesiono. "
                "Kopia nie zawiera haseł ani tokenów. Przed przywróceniem program sam zapisze kopię obecnego stanu, "
                "więc przywrócenie zawsze można cofnąć."
            ),
            font=F(13),
            text_color=MUTED,
            wraplength=640,
            justify="left",
        ).pack(anchor="w", padx=24)
        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(anchor="w", padx=24, pady=16)
        box = ctk.CTkScrollableFrame(win, fg_color=SURF)
        box.pack(fill="both", expand=True, padx=24, pady=(0, 20))

        def refresh():
            for w in box.winfo_children():
                w.destroy()
            items = backup.list_backups()[:15]
            if not items:
                ctk.CTkLabel(box, text=_("Nie ma jeszcze żadnej kopii."), font=F(13), text_color=MUTED).pack(
                    anchor="w", padx=12, pady=12
                )
            for path in items:
                info = backup.inspect_backup(path)
                line = ctk.CTkFrame(box, fg_color="transparent")
                line.pack(fill="x", padx=8, pady=4)
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(info.created))
                if info.ok:
                    desc = tr(
                        "{when} · {tracks} · decyzje: {matches} · przeniesione: {written}",
                        when=when,
                        tracks=songs(info.counts.get("tracks", 0)),
                        matches=info.counts.get("matches", 0),
                        written=info.counts.get("written", 0),
                    )
                    if "before-restore" in path.name:
                        desc += "  " + _("(stan sprzed przywrócenia)")
                else:
                    desc = when + " · " + info.error
                if info.ok:  # the button first, so a long (translated) description wraps instead of squeezing it
                    secondary(line, _("Przywróć"), lambda p=path, d=desc: restore(p, d), height=30).pack(
                        side="right", padx=(10, 0)
                    )
                ctk.CTkLabel(
                    line,
                    text=desc,
                    font=F(12),
                    text_color=TEXT if info.ok else BAD,
                    anchor="w",
                    justify="left",
                    wraplength=470,
                ).pack(side="left", fill="x", expand=True)

        def make():
            self.toast(_("Tworzę kopię bazy…"), AMBER)

            def done(path):
                self.toast(tr("Zapisano kopię bazy: {name}", name=path.name))
                refresh()

            self.bg(lambda: backup.create_backup(self.db), done)

        def restore(path, desc):
            if self._transfer_running():
                self.toast(_("Najpierw zatrzymaj trwający transfer."), BAD)
                return
            if not messagebox.askyesno(
                _("Przywrócić kopię?"),
                tr(
                    "Obecne dane programu zostaną zastąpione kopią:\n{desc}\n\n"
                    "Obecny stan zostanie najpierw zapisany jako osobna kopia. Kontynuować?",
                    desc=desc,
                ),
                parent=win,
            ):
                return

            def done(_safety):
                self._pl_loaded = False
                self.toast(_("Przywrócono kopię bazy."))
                refresh()
                self.show(self.step)

            self.bg(lambda: backup.restore_backup(self.db, path), done)

        primary(row, _("Utwórz kopię teraz"), make).pack(side="left")
        secondary(row, _("Otwórz folder"), lambda: os.startfile(backup.BACKUP_DIR), width=120).pack(
            side="left", padx=10
        )
        backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        refresh()

    def do_compare(self):
        self.toast(_("Porównuję biblioteki…"), AMBER)
        self.bg(
            lambda: library_tools.compare(self.db, self.backend), lambda t: self._textwin(_("Porównaj biblioteki"), t)
        )

    def do_stats(self):
        self._textwin(_("Statystyki"), library_tools.stats_text(self.db))

    def do_schedule(self):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title(_("Codzienna synchronizacja"))
        win.geometry("580x320")
        win.transient(self)
        win.after(100, win.lift)
        on = scheduler.exists()
        ctk.CTkLabel(win, text=_("Codzienna synchronizacja"), font=F(22, head=True), text_color=TEXT).pack(
            anchor="w", padx=24, pady=(20, 6)
        )
        ctk.CTkLabel(
            win,
            text=_(
                "Raz dziennie Windows uruchomi program w tle. Program przeniesie nowe polubione "
                "utwory i zmiany w playlistach, które już przeniosłeś. Komputer musi być wtedy włączony."
            ),
            font=F(13),
            text_color=MUTED,
            wraplength=520,
            justify="left",
        ).pack(anchor="w", padx=24)
        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(anchor="w", padx=24, pady=20)
        hour = ctk.CTkOptionMenu(
            row,
            values=[f"{h:02d}:00" for h in range(24)],
            fg_color=SURF,
            button_color=SURF_HI,
            text_color=TEXT,
            width=100,
        )
        hour.set("09:00")
        hour.pack(side="left")

        def enable():
            try:
                scheduler.create_daily(hour.get())
                self.toast(tr("Włączono codzienną synchronizację o {time}.", time=hour.get()))
                win.destroy()
            except Exception as exc:
                self.toast(tr("Nie udało się utworzyć zadania: {msg}", msg=exc), BAD)

        def disable():
            scheduler.remove()
            self.toast(_("Wyłączono codzienną synchronizację."))
            win.destroy()

        primary(row, _("Zmień godzinę") if on else _("Włącz"), enable, width=170).pack(side="left", padx=10)
        if on:
            secondary(row, _("Wyłącz"), disable, width=100).pack(side="left")
        ctk.CTkLabel(
            win, text=_("Teraz: włączona") if on else _("Teraz: wyłączona"), font=F(12), text_color=OK if on else MUTED
        ).pack(anchor="w", padx=24)

    def open_classic(self):
        subprocess.Popen(launch_command("--classic"))

    def open_settings(self):
        s = self.settings
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title(_("Ustawienia"))
        win.geometry("660x640")
        win.transient(self)
        win.after(100, win.lift)
        frm = ctk.CTkScrollableFrame(win, fg_color=BG)
        frm.pack(fill="both", expand=True, padx=16, pady=12)
        widgets: dict = {}

        def section(text):
            ctk.CTkLabel(frm, text=text, font=F(16, head=True), text_color=TEXT).pack(anchor="w", pady=(14, 4))

        def entry(label, key, value, hint="", show=None):
            ctk.CTkLabel(frm, text=label, font=F(12), text_color=MUTED).pack(anchor="w")
            e = ctk.CTkEntry(frm, width=440, fg_color=SURF, border_color=SURF_HI, show=show)
            e.insert(0, str(value))
            e.pack(anchor="w", pady=(0, 2))
            if hint:
                ctk.CTkLabel(frm, text=hint, font=F(10), text_color=FAINT).pack(anchor="w", pady=(0, 6))
            widgets[key] = e

        def choice(label, key, value, options: dict):
            ctk.CTkLabel(frm, text=label, font=F(12), text_color=MUTED).pack(anchor="w")
            inv = {v: k for k, v in options.items()}
            m = ctk.CTkOptionMenu(
                frm, values=list(options.values()), fg_color=SURF, button_color=SURF_HI, text_color=TEXT, width=440
            )
            m.set(options.get(value, list(options.values())[0]))
            m.pack(anchor="w", pady=(0, 8))
            widgets[key] = (m, inv)

        section("Spotify")
        entry("Client ID", "spotify_client_id", s.spotify_client_id, "developer.spotify.com/dashboard")
        section("YouTube")
        choice(
            _("Sposób zapisu"),
            "youtube_backend",
            s.youtube_backend,
            {
                "ytmusic": _("YouTube Music: pełne funkcje, bez dziennego limitu"),
                "dataapi": _("Oficjalne API Google: ok. 195 utworów dziennie"),
            },
        )
        from . import secure_store
        from .youtube.data_api_backend import CLIENT_SECRET

        g = secure_store.load_secret(CLIENT_SECRET) or {}
        entry(_("Google Client ID (tylko dla oficjalnego API)"), "g_id", g.get("client_id", ""))
        entry("Google Client Secret", "g_secret", g.get("client_secret", ""), show="•")
        section(_("Przenoszenie"))
        choice(
            _("Polubione utwory"),
            "liked_songs_mode",
            s.liked_songs_mode,
            {"like": _("Polub je na YouTube Music"), "playlist": _("Utwórz z nich osobną playlistę")},
        )
        choice(
            _("Nowe playlisty są"),
            "playlist_privacy",
            s.playlist_privacy,
            {"PRIVATE": _("Prywatne"), "UNLISTED": _("Niepubliczne (z linkiem)"), "PUBLIC": _("Publiczne")},
        )
        entry(_("Przedrostek nazw playlist"), "playlist_prefix", s.playlist_prefix, _("np. „[S] ”, puste = bez zmian"))
        entry(
            _("Automatycznie dodawaj od pewności (%)"),
            "auto_accept_score",
            s.auto_accept_score,
            _("niżej = mniej do sprawdzania, ale większe ryzyko pomyłki (domyślnie 80)"),
        )
        entry(_("Pokazuj do sprawdzenia od pewności (%)"), "review_score", s.review_score, _("domyślnie 55"))

        def save():
            try:
                for k, w in widgets.items():
                    if k in ("g_id", "g_secret"):
                        continue
                    if isinstance(w, tuple):
                        setattr(s, k, w[1][w[0].get()])
                    elif k in ("auto_accept_score", "review_score"):
                        setattr(s, k, float(w.get().replace(",", ".")))
                    else:
                        setattr(s, k, w.get() if k == "playlist_prefix" else w.get().strip())
            except ValueError:
                self.toast(_("Pewność musi być liczbą, np. 80."), BAD)
                return
            s.save()
            gid, gsec = widgets["g_id"].get().strip(), widgets["g_secret"].get().strip()
            if gid:
                from .youtube.data_api_backend import DataApiBackend

                DataApiBackend(self.db).set_client(gid, gsec)
            self._clients()
            win.destroy()
            self.toast(_("Zapisano ustawienia."))
            self.show(self.step)

        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(0, 14))
        primary(row, _("Zapisz"), save, width=160).pack(side="right")
        link(row, _("Otwórz log programu"), lambda: os.startfile(LOG_PATH) if LOG_PATH.exists() else None).pack(
            side="left"
        )

    def _close(self):
        if self.worker and self.worker.is_alive() and self.engine:
            self.engine.stop()
        self.destroy()


def run():
    Wizard().mainloop()
