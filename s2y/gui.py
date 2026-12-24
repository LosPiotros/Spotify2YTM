"""Tkinter GUI for Spotify -> YouTube Music."""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import traceback
import webbrowser
from tkinter import messagebox, scrolledtext, ttk

from . import __version__, library_tools
from .config import DATA_DIR, DB_PATH, EXPORT_DIR, Settings
from .db import DB
from .models import Candidate
from .spotify_client import SpotifyClient
from .transfer import TransferEngine, public_searcher
from .youtube import make_backend

log = logging.getLogger(__name__)
CHECK, UNCHECK = "☑", "☐"
SPECIAL = {
    "liked": "❤  Liked Songs (polubione)",
    "albums": "💿  Zapisane albumy",
    "artists": "🎤  Obserwowani wykonawcy",
}
YT_ID_RE = re.compile(r"(?:v=|youtu\.be/|/watch/|^)([A-Za-z0-9_-]{11})(?:[&?#/]|$)")

HEADERS_HELP = """Jak połączyć YouTube Music (jednorazowo, ok. 1 min):

1. Otwórz https://music.youtube.com w Chrome/Edge/Firefox i zaloguj się na swoje konto.
2. Naciśnij F12 → zakładka „Network” (Sieć).
3. W filtrze wpisz:  browse   i kliknij w YouTube Music np. „Biblioteka”.
4. Kliknij żądanie POST „browse?…” → sekcja „Request Headers” (Nagłówki żądania).
   • Chrome/Edge: zaznacz wszystko od „accept: */*” do końca i skopiuj
     (albo prawy przycisk na żądaniu → Copy → Copy request headers).
   • Firefox: prawy przycisk → Copy Value → Copy Request Headers.
5. Wklej poniżej i kliknij „Połącz”.

Nagłówki zawierają cookie Twojej sesji – są szyfrowane Windows DPAPI i nigdy nie
opuszczają komputera. Wylogowanie z YouTube Music w przeglądarce unieważnia je."""


def parse_video_id(text: str) -> str | None:
    text = text.strip()
    m = YT_ID_RE.search(text)
    return m.group(1) if m else None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Spotify → YouTube Music  v{__version__}")
        self.geometry("1180x760")
        self.minsize(980, 620)
        self.settings = Settings.load()
        self.db = DB(DB_PATH)
        self.q: queue.Queue = queue.Queue()
        self.engine: TransferEngine | None = None
        self.worker: threading.Thread | None = None
        self.checked: set[str] = set()
        self._make_clients()
        self._style()
        self._build()
        self.after(100, self._poll)
        self.after(300, self._startup)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------ plumbing
    def _make_clients(self):
        self.spotify = SpotifyClient(self.settings.spotify_client_id, self.settings.spotify_redirect_port)
        self.backend = make_backend(self.settings.youtube_backend, self.db)

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("vista" if sys.platform == "win32" else "clam")
        except tk.TclError:
            st.theme_use("clam")
        st.configure("Treeview", rowheight=24)
        st.configure("Big.TButton", padding=(12, 6))
        st.configure("Status.TLabel", foreground="#555")
        st.configure("Ok.TLabel", foreground="#1a7f37")
        st.configure("Bad.TLabel", foreground="#b42318")

    def bg(self, fn, done=None, busy: str | None = None):
        """Run fn in a thread; call done(result) or show error in the GUI thread."""
        if busy:
            self.status_var.set(busy)

        def runner():
            try:
                res = fn()
                self.q.put(("call", done, res))
            except Exception as exc:
                log.exception("Background task failed")
                self.q.put(("error", str(exc), traceback.format_exc()))

        threading.Thread(target=runner, daemon=True).start()

    def _poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "call":
                    _, cb, res = item
                    if cb:
                        cb(res)
                elif item[0] == "error":
                    self.status_var.set("Błąd")
                    self._log(item[1], "error")
                    messagebox.showerror("Błąd", item[1])
                elif item[0] == "event":
                    self._on_event(item[1])
        except queue.Empty:
            pass
        self.after(100, self._poll)

    # --------------------------------------------------------------- build
    def _build(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Button(top, text="Connect Spotify", style="Big.TButton", command=self.connect_spotify).pack(side="left")
        self.sp_lbl = ttk.Label(top, text="Spotify: niepołączony", style="Bad.TLabel", width=30)
        self.sp_lbl.pack(side="left", padx=(6, 18))
        ttk.Button(top, text="Connect YouTube", style="Big.TButton", command=self.connect_youtube).pack(side="left")
        self.yt_lbl = ttk.Label(top, text="YouTube: niepołączony", style="Bad.TLabel", width=34)
        self.yt_lbl.pack(side="left", padx=6)
        ttk.Button(top, text="⚙ Ustawienia", command=self.open_settings).pack(side="right")
        ttk.Button(top, text="📁 Dane", command=lambda: os.startfile(DATA_DIR)).pack(side="right", padx=4)

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8)
        self._build_library()
        self._build_review()
        self._build_stats()
        self._build_log()

        bottom = ttk.Frame(self, padding=8)
        bottom.pack(fill="x")
        self.phase_var = tk.StringVar(value="Gotowy")
        ttk.Label(bottom, textvariable=self.phase_var).pack(anchor="w")
        self.pbar = ttk.Progressbar(bottom, mode="determinate")
        self.pbar.pack(fill="x", pady=4)
        row = ttk.Frame(bottom)
        row.pack(fill="x")
        self.counters = {}
        for key, label in [
            ("tracks", "Utwory"),
            ("matched", "Dopasowane"),
            ("added", "Przeniesione"),
            ("already_present", "Już były"),
            ("review", "Do weryfikacji"),
            ("notfound", "Nie znaleziono"),
            ("duplicates", "Duplikaty"),
            ("errors", "Błędy"),
        ]:
            v = tk.StringVar(value=f"{label}: 0")
            self.counters[key] = (v, label)
            ttk.Label(row, textvariable=v, width=17).pack(side="left")
        self.status_var = tk.StringVar(value="")
        ttk.Label(bottom, textvariable=self.status_var, style="Status.TLabel").pack(anchor="w")

    def _build_library(self):
        f = ttk.Frame(self.nb, padding=6)
        self.nb.add(f, text="  Biblioteka Spotify  ")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="⟳ Odśwież playlisty", command=self.refresh_playlists).pack(side="left")
        ttk.Button(bar, text="Zaznacz wszystko", command=lambda: self._check_all(True)).pack(side="left", padx=4)
        ttk.Button(bar, text="Odznacz", command=lambda: self._check_all(False)).pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self._fill_tree())
        ttk.Label(bar, text="   Szukaj:").pack(side="left")
        ttk.Entry(bar, textvariable=self.filter_var, width=24).pack(side="left")
        self.only_mine = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="tylko moje", variable=self.only_mine, command=self._fill_tree).pack(
            side="left", padx=6
        )

        cols = ("sel", "name", "tracks", "owner", "status")
        tv = ttk.Treeview(f, columns=cols, show="headings", selectmode="extended")
        for c, t, w, a in [
            ("sel", "", 36, "center"),
            ("name", "Playlista", 420, "w"),
            ("tracks", "Utwory", 70, "e"),
            ("owner", "Właściciel", 170, "w"),
            ("status", "Status na YouTube", 330, "w"),
        ]:
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor=a, stretch=c in ("name", "status"))
        sb = ttk.Scrollbar(f, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        tv.bind("<Button-1>", self._tree_click)
        tv.bind("<space>", lambda e: self._toggle_selected())
        tv.tag_configure("special", font=("Segoe UI", 9, "bold"))
        tv.tag_configure("err", foreground="#b42318")
        self.tree = tv

        side = ttk.Frame(f, padding=(10, 0))
        side.pack(side="left", fill="y")
        ttk.Label(side, text="Transfer", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(0, 6))
        ttk.Button(
            side,
            text="▶ Przenieś zaznaczone",
            style="Big.TButton",
            command=lambda: self.start("transfer", self._selected_targets()),
        ).pack(fill="x", pady=2)
        ttk.Button(
            side,
            text="⏩ Transfer All",
            style="Big.TButton",
            command=lambda: self.start("transfer", self._all_targets()),
        ).pack(fill="x", pady=2)
        ttk.Button(
            side,
            text="❤ Tylko Liked Songs",
            style="Big.TButton",
            command=lambda: self.start("transfer", [{"kind": "liked", "name": "Liked Songs"}]),
        ).pack(fill="x", pady=2)
        ttk.Separator(side).pack(fill="x", pady=8)
        ttk.Button(
            side, text="🔍 Tylko dopasuj (bez zapisu)", command=lambda: self.start("match", self._selected_targets())
        ).pack(fill="x", pady=2)
        ttk.Button(side, text="💾 Pobierz i zrób kopię", command=self.backup).pack(fill="x", pady=2)
        ttk.Separator(side).pack(fill="x", pady=8)
        self.pause_btn = ttk.Button(side, text="⏸ Pauza", command=self.toggle_pause, state="disabled")
        self.pause_btn.pack(fill="x", pady=2)
        self.stop_btn = ttk.Button(side, text="⏹ Zatrzymaj", command=self.stop, state="disabled")
        self.stop_btn.pack(fill="x", pady=2)
        ttk.Separator(side).pack(fill="x", pady=8)
        ttk.Button(side, text="⏰ Codzienna synchronizacja…", command=self.schedule_sync).pack(fill="x", pady=2)
        ttk.Label(
            side,
            text="Przerwany transfer wznowisz\nklikając go ponownie – program\npomija to, co już przeniósł.",
            style="Status.TLabel",
            justify="left",
        ).pack(anchor="w", pady=10)

    def _build_review(self):
        f = ttk.Frame(self.nb, padding=6)
        self.nb.add(f, text="  Weryfikacja dopasowań  ")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="⟳ Odśwież", command=self.load_review).pack(side="left")
        self.review_filter = tk.StringVar(value="review+notfound")
        ttk.Combobox(
            bar,
            textvariable=self.review_filter,
            state="readonly",
            width=22,
            values=["review+notfound", "review", "notfound", "rejected", "manual", "auto"],
        ).pack(side="left", padx=6)
        self.review_filter.trace_add("write", lambda *_: self.load_review())
        ttk.Button(bar, text="Ponów wyszukiwanie wszystkich niedopasowanych", command=self.retry_unmatched).pack(
            side="left", padx=6
        )
        ttk.Label(bar, text="  Akceptuj najlepsze z score ≥").pack(side="left")
        self.bulk_score = tk.StringVar(value="70")
        ttk.Entry(bar, textvariable=self.bulk_score, width=5).pack(side="left")
        ttk.Button(bar, text="Akceptuj hurtem", command=self.bulk_accept).pack(side="left", padx=4)

        pw = ttk.PanedWindow(f, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw)
        pw.add(left, weight=3)
        cols = ("status", "track", "best", "score")
        rv = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse")
        for c, t, w in [
            ("status", "Status", 80),
            ("track", "Utwór Spotify", 300),
            ("best", "Najlepszy kandydat", 300),
            ("score", "Score", 55),
        ]:
            rv.heading(c, text=t)
            rv.column(c, width=w, stretch=c in ("track", "best"))
        sb = ttk.Scrollbar(left, orient="vertical", command=rv.yview)
        rv.configure(yscrollcommand=sb.set)
        rv.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        rv.bind("<<TreeviewSelect>>", lambda e: self._show_candidates())
        self.rv = rv

        right = ttk.Frame(pw, padding=(8, 0))
        pw.add(right, weight=2)
        self.rev_info = tk.StringVar(value="Wybierz utwór z listy")
        ttk.Label(
            right, textvariable=self.rev_info, wraplength=420, justify="left", font=("Segoe UI", 10, "bold")
        ).pack(anchor="w")
        ttk.Label(right, text="Kandydaci (dwuklik = otwórz w przeglądarce):").pack(anchor="w", pady=(8, 2))
        self.cand_list = tk.Listbox(right, height=10, font=("Consolas", 9), activestyle="dotbox")
        self.cand_list.pack(fill="both", expand=True)
        self.cand_list.bind("<Double-Button-1>", lambda e: self._open_candidate())
        self.cand_reason = tk.StringVar()
        self.cand_list.bind("<<ListboxSelect>>", lambda e: self._show_reason())
        ttk.Label(right, textvariable=self.cand_reason, wraplength=420, style="Status.TLabel", justify="left").pack(
            anchor="w", pady=2
        )
        btns = ttk.Frame(right)
        btns.pack(fill="x", pady=4)
        ttk.Button(btns, text="✔ Akceptuj wybranego", command=self.accept_candidate).pack(side="left")
        ttk.Button(btns, text="✖ Pomiń utwór", command=self.reject_track).pack(side="left", padx=4)
        ttk.Button(btns, text="▶ Odsłuchaj", command=self._open_candidate).pack(side="left")
        q = ttk.Frame(right)
        q.pack(fill="x", pady=4)
        ttk.Label(q, text="Własne zapytanie:").pack(side="left")
        self.custom_q = tk.StringVar()
        ttk.Entry(q, textvariable=self.custom_q).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(q, text="Szukaj", command=self.custom_search).pack(side="left")
        u = ttk.Frame(right)
        u.pack(fill="x", pady=4)
        ttk.Label(u, text="Link / ID YouTube:").pack(side="left")
        self.manual_url = tk.StringVar()
        ttk.Entry(u, textvariable=self.manual_url).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(u, text="Użyj", command=self.use_url).pack(side="left")
        ttk.Label(
            right,
            text="Po weryfikacji uruchom transfer ponownie – zatwierdzone utwory\n"
            "zostaną dopisane i ustawione we właściwej kolejności.",
            style="Status.TLabel",
        ).pack(anchor="w", pady=6)

    def _build_stats(self):
        f = ttk.Frame(self.nb, padding=6)
        self.nb.add(f, text="  Statystyki i porównanie  ")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="📊 Statystyki", command=self.show_stats).pack(side="left")
        ttk.Button(bar, text="⚖ Porównaj Spotify ↔ YouTube Music", command=self.compare).pack(side="left", padx=4)
        ttk.Button(bar, text="⬇ Eksport JSON + CSV", command=self.export).pack(side="left")
        ttk.Button(
            bar,
            text="📁 Folder eksportów",
            command=lambda: (EXPORT_DIR.mkdir(exist_ok=True, parents=True), os.startfile(EXPORT_DIR)),
        ).pack(side="left", padx=4)
        self.stats_txt = scrolledtext.ScrolledText(f, font=("Consolas", 10), wrap="none")
        self.stats_txt.pack(fill="both", expand=True)

    def _build_log(self):
        f = ttk.Frame(self.nb, padding=6)
        self.nb.add(f, text="  Log  ")
        self.log_txt = scrolledtext.ScrolledText(f, font=("Consolas", 9), state="disabled")
        self.log_txt.pack(fill="both", expand=True)
        self.log_txt.tag_configure("error", foreground="#b42318")
        self.log_txt.tag_configure("warn", foreground="#9a6700")
        self.log_txt.tag_configure("ok", foreground="#1a7f37")

    # ------------------------------------------------------------- helpers
    def _log(self, msg: str, level: str = "info"):
        self.log_txt.configure(state="normal")
        self.log_txt.insert("end", msg + "\n", level)
        self.log_txt.see("end")
        self.log_txt.configure(state="disabled")

    def _set_text(self, widget, text: str):
        widget.delete("1.0", "end")
        widget.insert("1.0", text)

    def _startup(self):
        self._update_conn_labels()
        self._fill_tree()
        if not self.settings.spotify_client_id:
            messagebox.showinfo(
                "Pierwsze uruchomienie",
                "Wpisz Spotify Client ID w Ustawieniach (instrukcja: docs/README.pl.md, sekcja 3).\n\n"
                + SpotifyClient.dashboard_hint(self.settings.spotify_redirect_port),
            )
            self.open_settings()
        elif self.spotify.connected:
            self.refresh_playlists()

    def _update_conn_labels(self):
        if self.spotify.connected:
            self.sp_lbl.configure(text="Spotify: połączony ✔", style="Ok.TLabel")
        else:
            self.sp_lbl.configure(text="Spotify: niepołączony", style="Bad.TLabel")
        kind = "YouTube Music" if self.backend.name == "ytmusic" else "YouTube Data API"
        if self.backend.connected:
            self.yt_lbl.configure(text=f"{kind}: połączony ✔ {self.backend.quota_info()}", style="Ok.TLabel")
        else:
            self.yt_lbl.configure(text=f"{kind}: niepołączony", style="Bad.TLabel")

    # ---------------------------------------------------------- connecting
    def connect_spotify(self):
        if not self.settings.spotify_client_id:
            self.open_settings()
            return
        self.spotify = SpotifyClient(self.settings.spotify_client_id, self.settings.spotify_redirect_port)

        def done(me):
            self._update_conn_labels()
            self._log(f"Połączono ze Spotify jako {me.get('display_name') or me.get('id')}", "ok")
            self.refresh_playlists()

        self.bg(self.spotify.authorize, done, busy="Zaloguj się w otwartej karcie przeglądarki…")

    def connect_youtube(self):
        if self.backend.name == "dataapi":
            if not getattr(self.backend, "client", {}).get("client_id"):
                messagebox.showinfo("YouTube Data API", "Najpierw podaj Google OAuth Client ID/Secret w Ustawieniach.")
                self.open_settings()
                return

            def done(label):
                self._update_conn_labels()
                self._log(f"Połączono z YouTube (Data API): {label}", "ok")

            self.bg(self.backend.authorize, done, busy="Zaloguj się kontem Google w przeglądarce…")
            return
        win = tk.Toplevel(self)
        win.title("Połącz YouTube Music")
        win.geometry("760x620")
        win.transient(self)
        ttk.Label(win, text=HEADERS_HELP, justify="left", padding=10).pack(anchor="w")
        ttk.Button(
            win, text="Otwórz music.youtube.com", command=lambda: webbrowser.open("https://music.youtube.com")
        ).pack(anchor="w", padx=10)
        txt = scrolledtext.ScrolledText(win, height=14, font=("Consolas", 8))
        txt.pack(fill="both", expand=True, padx=10, pady=8)

        def go():
            raw = txt.get("1.0", "end")

            def done(label):
                win.destroy()
                self._update_conn_labels()
                self._log(f"Połączono z YouTube Music: {label}", "ok")

            self.bg(lambda: self.backend.connect_with_headers(raw), done, busy="Sprawdzam sesję YouTube Music…")

        ttk.Button(win, text="Połącz", style="Big.TButton", command=go).pack(pady=(0, 10))

    # ------------------------------------------------------------- library
    def refresh_playlists(self):
        def work():
            pls = self.spotify.playlists()
            self.db.upsert_playlists(pls)
            return pls

        self.bg(
            work,
            lambda pls: (self._fill_tree(), self.status_var.set(f"{len(pls)} playlist ze Spotify")),
            busy="Pobieram playlisty ze Spotify…",
        )

    def _fill_tree(self):
        tv = self.tree
        tv.delete(*tv.get_children())
        flt = self.filter_var.get().lower().strip()
        liked_n = len(self.db.kv_get("liked_ids", []))
        for key, name in SPECIAL.items():
            extra = f"{liked_n}" if key == "liked" and liked_n else ""
            tv.insert(
                "",
                "end",
                iid=key,
                values=(CHECK if key in self.checked else UNCHECK, name, extra, "", ""),
                tags=("special",),
            )
        me = None
        if self.spotify.connected:
            try:
                me = (self.spotify._me or {}).get("display_name")
            except Exception:
                me = None
        for r in self.db._q("SELECT * FROM playlists ORDER BY name COLLATE NOCASE"):
            if flt and flt not in (r["name"] or "").lower():
                continue
            if self.only_mine.get() and me and r["owner"] != me:
                continue
            if r["last_error"]:
                status, tags = f"✗ {r['last_error'][:70]}", ("err",)
            elif r["yt_playlist_id"]:
                n = len(self.db.written_ids(r["spotify_id"]))
                status, tags = f"✔ przeniesiona (+{n} dodanych przez program)", ()
            else:
                status, tags = "—", ()
            pid = r["spotify_id"]
            tv.insert(
                "",
                "end",
                iid=pid,
                values=(CHECK if pid in self.checked else UNCHECK, r["name"], r["total"], r["owner"], status),
                tags=tags,
            )

    def _tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        iid = self.tree.identify_row(event.y)
        if iid and self.tree.identify_column(event.x) == "#1":
            self._toggle(iid)
            return "break"

    def _toggle(self, iid):
        if iid in self.checked:
            self.checked.discard(iid)
        else:
            self.checked.add(iid)
        self.tree.set(iid, "sel", CHECK if iid in self.checked else UNCHECK)

    def _toggle_selected(self):
        for iid in self.tree.selection():
            self._toggle(iid)

    def _check_all(self, on: bool):
        for iid in self.tree.get_children():
            if on:
                self.checked.add(iid)
            else:
                self.checked.discard(iid)
            self.tree.set(iid, "sel", CHECK if on else UNCHECK)

    def _target(self, iid: str) -> dict:
        if iid in SPECIAL:
            return {"kind": iid, "name": SPECIAL[iid]}
        return {"kind": "playlist", "id": iid, "name": self.tree.set(iid, "name") if self.tree.exists(iid) else iid}

    def _selected_targets(self) -> list[dict]:
        order = [i for i in self.tree.get_children() if i in self.checked]
        return [self._target(i) for i in order]

    def _all_targets(self) -> list[dict]:
        pls = [self._target(r["spotify_id"]) for r in self.db._q("SELECT spotify_id FROM playlists ORDER BY name")]
        return pls + [self._target("liked"), self._target("albums"), self._target("artists")]

    # ------------------------------------------------------------ transfer
    def start(self, mode: str, targets: list[dict], rematch: bool = False):
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("Trwa transfer", "Poczekaj na zakończenie albo zatrzymaj bieżący transfer.")
            return
        if not targets:
            messagebox.showinfo("Nic nie zaznaczono", "Zaznacz playlisty (kliknij ☐ w pierwszej kolumnie).")
            return
        if not self.spotify.connected:
            messagebox.showwarning("Spotify", "Najpierw połącz Spotify.")
            return
        if mode == "transfer" and not self.backend.connected:
            messagebox.showwarning("YouTube", "Najpierw połącz YouTube.")
            return
        if mode == "transfer" and len(targets) > 3:
            if not messagebox.askyesno("Potwierdź", f"Przenieść {len(targets)} pozycji na YouTube Music?"):
                return
        for v, label in self.counters.values():
            v.set(f"{label}: 0")
        self.engine = TransferEngine(
            self.settings, self.db, self.spotify, self.backend, emit=lambda e: self.q.put(("event", e))
        )
        self.pause_btn.configure(state="normal", text="⏸ Pauza")
        self.stop_btn.configure(state="normal")
        self._log(f"=== Start: {mode}, {len(targets)} pozycji ===", "ok")
        eng = self.engine
        self.worker = threading.Thread(target=lambda: eng.run(targets, mode, rematch), daemon=True)
        self.worker.start()

    def toggle_pause(self):
        if not self.engine:
            return
        if self.engine.paused:
            self.engine.resume()
            self.pause_btn.configure(text="⏸ Pauza")
        else:
            self.engine.pause()
            self.pause_btn.configure(text="▶ Wznów")

    def stop(self):
        if self.engine:
            self.engine.stop()
            self.phase_var.set("Zatrzymywanie… (kończę bieżącą operację)")

    def _on_event(self, e: dict):
        t = e["type"]
        if t == "log":
            self._log(e["msg"], e.get("level", "info"))
        elif t == "progress":
            total, cur = e.get("total") or 0, e.get("current") or 0
            if total:
                self.pbar.configure(mode="determinate", maximum=total, value=cur)
                self.phase_var.set(f"{e['phase']}  {cur}/{total}  {e.get('label', '')}")
            else:
                self.pbar.configure(mode="indeterminate")
                self.pbar.step(5)
                self.phase_var.set(e["phase"])
        elif t == "stats":
            for k, (v, label) in self.counters.items():
                v.set(f"{label}: {e['stats'].get(k, 0)}")
        elif t == "match" and e["status"] != "auto":
            self._log(f"  [{e['status']}] {e['track']}  →  {e['best'] or 'brak wyników'}", "warn")
        elif t == "state":
            self.status_var.set("Pauza" if e["state"] == "paused" else "Trwa transfer…")
        elif t == "done":
            s = e["summary"]
            self.pbar.configure(mode="determinate", value=0)
            self.pause_btn.configure(state="disabled", text="⏸ Pauza")
            self.stop_btn.configure(state="disabled")
            msg = {
                "ok": "Zakończono",
                "stopped": "Zatrzymano",
                "quota": "Limit API – wznów jutro",
                "error": "Zakończono z błędem",
            }[s["result"]]
            self.phase_var.set(
                f"{msg}: dodano {s.get('added', 0)}, do weryfikacji {s.get('review', 0)}, "
                f"nie znaleziono {s.get('notfound', 0)}"
            )
            self._log(f"=== {msg} === {json.dumps(s, ensure_ascii=False)}", "ok" if s["result"] == "ok" else "warn")
            self._fill_tree()
            self._update_conn_labels()
            self.load_review()
            if s.get("review") or s.get("notfound"):
                self.status_var.set("Część utworów czeka na weryfikację – zakładka „Weryfikacja dopasowań”.")

    def backup(self):
        targets = self._selected_targets() or self._all_targets()
        targets = [t for t in targets if t["kind"] in ("playlist", "liked")]
        self.start("fetch", targets)
        self._log("Po pobraniu kliknij „Eksport JSON + CSV” w zakładce Statystyki.")

    # -------------------------------------------------------------- review
    def load_review(self):
        f = self.review_filter.get()
        statuses = ("review", "notfound") if f == "review+notfound" else (f,)
        rv = self.rv
        rv.delete(*rv.get_children())
        for r in self.db.review_items(statuses)[:3000]:
            cands = json.loads(r["candidates"] or "[]")
            best = cands[0] if cands else None
            if r["status"] in ("auto", "manual") and r["video_id"]:
                best = next((c for c in cands if c["video_id"] == r["video_id"]), best)
            label = f"{', '.join(json.loads(r['artists']))} – {r['name']}"
            rv.insert(
                "",
                "end",
                iid=r["spotify_id"],
                values=(
                    r["status"],
                    label,
                    f"{best['title']} ({', '.join(best['artists'][:2])})" if best else "—",
                    f"{best['score']:.0f}" if best else "",
                ),
            )
        self.nb.tab(1, text=f"  Weryfikacja dopasowań ({len(rv.get_children())})  ")

    def _cur_sid(self) -> str | None:
        sel = self.rv.selection()
        return sel[0] if sel else None

    def _show_candidates(self):
        sid = self._cur_sid()
        if not sid:
            return
        t = self.db.track(sid)
        if not t:
            return
        self.rev_info.set(
            f"{t.label}\nAlbum: {t.album}   Czas: {t.duration_ms // 60000}:{t.duration_ms // 1000 % 60:02d}"
        )
        self.custom_q.set(f"{t.primary_artist} {t.name}")
        self._cands = self.db.candidates(sid)
        self.cand_list.delete(0, "end")
        for c in self._cands:
            d = f"{c.duration_s // 60}:{c.duration_s % 60:02d}" if c.duration_s else "?:??"
            self.cand_list.insert(
                "end", f"{c.score:5.1f} │ {d} │ {c.kind[:18]:18} │ {', '.join(c.artists[:2])[:22]:22} │ {c.title}"
            )
        if self._cands:
            self.cand_list.selection_set(0)
            self._show_reason()

    def _sel_cand(self) -> Candidate | None:
        sel = self.cand_list.curselection()
        cands = getattr(self, "_cands", [])
        return cands[sel[0]] if sel and sel[0] < len(cands) else None

    def _show_reason(self):
        c = self._sel_cand()
        self.cand_reason.set(" · ".join(c.reasons) if c else "")

    def _open_candidate(self):
        c = self._sel_cand()
        if c:
            webbrowser.open(f"https://music.youtube.com/watch?v={c.video_id}")

    def _next_review(self, sid):
        nxt = self.rv.next(sid)
        self.rv.delete(sid)
        if nxt:
            self.rv.selection_set(nxt)
            self.rv.see(nxt)

    def accept_candidate(self):
        sid, c = self._cur_sid(), self._sel_cand()
        if sid and c:
            self.db.set_match(sid, "manual", c.video_id, c.score)
            self._next_review(sid)

    def reject_track(self):
        sid = self._cur_sid()
        if sid:
            m = self.db.get_match(sid)
            self.db.set_match(sid, "rejected", None, m["score"] if m else 0)
            self._next_review(sid)

    def use_url(self):
        sid = self._cur_sid()
        vid = parse_video_id(self.manual_url.get())
        if not sid or not vid:
            messagebox.showwarning("Link", "Wybierz utwór i wklej link YouTube / YouTube Music lub 11-znakowe ID.")
            return
        self.db.set_match(sid, "manual", vid, 100)
        self.manual_url.set("")
        self._next_review(sid)

    def custom_search(self):
        sid = self._cur_sid()
        query = self.custom_q.get().strip()
        if not sid or not query:
            return
        t = self.db.track(sid)

        def work():
            from .matcher import Matcher

            m = Matcher(public_searcher(), self.settings.auto_accept_score, self.settings.review_score)
            status, cands = m.match(t, custom_query=query)
            old = {c.video_id: c for c in self.db.candidates(sid)}
            for c in cands:
                old[c.video_id] = c
            merged = sorted(old.values(), key=lambda c: c.score, reverse=True)[:12]
            cur = self.db.get_match(sid)
            self.db.set_match(
                sid,
                cur["status"] if cur else "review",
                cur["video_id"] if cur else None,
                merged[0].score if merged else 0,
                merged,
            )
            return len(cands)

        self.bg(
            work, lambda n: (self._show_candidates(), self.status_var.set(f"Znaleziono {n} wyników")), busy="Szukam…"
        )

    def bulk_accept(self):
        try:
            th = float(self.bulk_score.get())
        except ValueError:
            return
        n = 0
        for r in self.db.review_items(("review",)):
            cands = json.loads(r["candidates"] or "[]")
            if cands and cands[0]["score"] >= th:
                self.db.set_match(r["spotify_id"], "manual", cands[0]["video_id"], cands[0]["score"])
                n += 1
        self._log(f"Zaakceptowano hurtem {n} dopasowań (score ≥ {th:.0f})", "ok")
        self.load_review()

    def retry_unmatched(self):
        targets = self._selected_targets() or self._all_targets()
        targets = [t for t in targets if t["kind"] in ("playlist", "liked")]
        self.start("match", targets, rematch=True)

    # --------------------------------------------------------------- stats
    def show_stats(self):
        self._set_text(self.stats_txt, library_tools.stats_text(self.db))

    def compare(self):
        self.bg(
            lambda: library_tools.compare(self.db, self.backend),
            lambda txt: (self._set_text(self.stats_txt, txt), self.status_var.set("")),
            busy="Porównuję biblioteki…",
        )

    def export(self):
        def done(paths):
            self._set_text(self.stats_txt, "Zapisano:\n" + "\n".join(str(p) for p in paths))
            os.startfile(EXPORT_DIR)

        self.bg(lambda: library_tools.export(self.db), done, busy="Eksportuję…")

    # ------------------------------------------------------------ schedule
    def schedule_sync(self):
        from . import scheduler  # same task as the wizard creates: one implementation

        if not messagebox.askyesno(
            "Codzienna synchronizacja",
            "Utworzyć zadanie w Harmonogramie zadań Windows, które codziennie o 9:00 przeniesie nowe "
            "Liked Songs (i zmiany w już przeniesionych playlistach)?\n\n" + scheduler.command(),
        ):
            return
        try:
            out = scheduler.create_daily("09:00")
            self._log(out or "Zadanie utworzone", "ok")
            messagebox.showinfo(
                "Gotowe", f"Zadanie utworzone. Usuniesz je: Harmonogram zadań → „{scheduler.TASK_NAME}”."
            )
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            messagebox.showerror("Błąd", str(exc))

    # ------------------------------------------------------------ settings
    def open_settings(self):
        s = self.settings
        win = tk.Toplevel(self)
        win.title("Ustawienia")
        win.transient(self)
        win.grab_set()
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)
        vars_: dict[str, tk.Variable] = {}
        r = 0

        def row(label, key, var, widget=None, hint=""):
            nonlocal r
            ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=3)
            w = widget(frm, var) if widget else ttk.Entry(frm, textvariable=var, width=48)
            w.grid(row=r, column=1, sticky="we", pady=3)
            if hint:
                ttk.Label(frm, text=hint, style="Status.TLabel").grid(row=r, column=2, sticky="w", padx=6)
            vars_[key] = var
            r += 1

        def combo(values):
            return lambda parent, var: ttk.Combobox(parent, textvariable=var, values=values, state="readonly", width=46)

        ttk.Label(frm, text="Spotify", font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w")
        r += 1
        row(
            "Client ID",
            "spotify_client_id",
            tk.StringVar(value=s.spotify_client_id),
            hint="developer.spotify.com/dashboard",
        )
        row(
            "Port przekierowania",
            "spotify_redirect_port",
            tk.IntVar(value=s.spotify_redirect_port),
            hint=f"Redirect URI: http://127.0.0.1:{s.spotify_redirect_port}/callback",
        )
        ttk.Label(frm, text="YouTube", font=("Segoe UI", 10, "bold")).grid(row=r, column=0, sticky="w", pady=(10, 0))
        r += 1
        row(
            "Backend",
            "youtube_backend",
            tk.StringVar(value=s.youtube_backend),
            combo(["ytmusic", "dataapi"]),
            hint="ytmusic = pełne funkcje; dataapi = oficjalne API, ~195 utworów/dzień",
        )
        g = getattr(self.backend, "client", {}) if self.backend.name == "dataapi" else {}
        from .youtube.data_api_backend import CLIENT_SECRET
        from . import secure_store

        g = g or secure_store.load_secret(CLIENT_SECRET) or {}
        row("Google Client ID", "g_id", tk.StringVar(value=g.get("client_id", "")), hint="tylko dla dataapi")
        row(
            "Google Client Secret",
            "g_secret",
            tk.StringVar(value=g.get("client_secret", "")),
            lambda p, v: ttk.Entry(p, textvariable=v, show="•", width=48),
            hint="szyfrowane DPAPI",
        )
        ttk.Label(frm, text="Dopasowywanie i transfer", font=("Segoe UI", 10, "bold")).grid(
            row=r, column=0, sticky="w", pady=(10, 0)
        )
        r += 1
        row(
            "Auto-akceptacja od score",
            "auto_accept_score",
            tk.DoubleVar(value=s.auto_accept_score),
            hint="domyślnie 80",
        )
        row("Weryfikacja od score", "review_score", tk.DoubleVar(value=s.review_score), hint="poniżej = nie znaleziono")
        row(
            "Prywatność playlist",
            "playlist_privacy",
            tk.StringVar(value=s.playlist_privacy),
            combo(["PRIVATE", "UNLISTED", "PUBLIC"]),
        )
        row("Prefiks nazw playlist", "playlist_prefix", tk.StringVar(value=s.playlist_prefix), hint="np. „[S] ”")
        row(
            "Liked Songs →",
            "liked_songs_mode",
            tk.StringVar(value=s.liked_songs_mode),
            combo(["like", "playlist"]),
            hint="like = polub na YTM; playlist = osobna playlista",
        )
        row("Nazwa playlisty Liked", "liked_songs_playlist_name", tk.StringVar(value=s.liked_songs_playlist_name))
        row(
            "Pomijaj duplikaty w playliście",
            "skip_duplicates_in_playlist",
            tk.BooleanVar(value=s.skip_duplicates_in_playlist),
            lambda p, v: ttk.Checkbutton(p, variable=v),
        )
        row(
            "Opóźnienie między żądaniami [s]",
            "request_delay_s",
            tk.DoubleVar(value=s.request_delay_s),
            hint="większe = bezpieczniej dla limitów",
        )
        frm.columnconfigure(1, weight=1)

        def save():
            try:
                for k, v in vars_.items():
                    if k in ("g_id", "g_secret"):
                        continue
                    setattr(s, k, v.get().strip() if isinstance(v.get(), str) else v.get())
            except tk.TclError as exc:
                messagebox.showerror("Błąd", f"Nieprawidłowa wartość: {exc}", parent=win)
                return
            s.save()
            gid, gsec = vars_["g_id"].get().strip(), vars_["g_secret"].get().strip()
            self._make_clients()
            if gid and self.backend.name == "dataapi":
                self.backend.set_client(gid, gsec)
            win.destroy()
            self._update_conn_labels()
            self._log("Zapisano ustawienia", "ok")

        b = ttk.Frame(frm)
        b.grid(row=r, column=0, columnspan=3, pady=(12, 0), sticky="e")
        ttk.Button(
            b, text="Wyloguj Spotify", command=lambda: (self.spotify.disconnect(), self._update_conn_labels())
        ).pack(side="left", padx=4)
        ttk.Button(
            b, text="Wyloguj YouTube", command=lambda: (self.backend.disconnect(), self._update_conn_labels())
        ).pack(side="left", padx=4)
        ttk.Button(b, text="Zapisz", style="Big.TButton", command=save).pack(side="left", padx=4)

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("Zamknąć?", "Transfer trwa. Zatrzymać i zamknąć? (postęp jest zapisany)"):
                return
            if self.engine:
                self.engine.stop()
        self.destroy()


def run():
    app = App()
    app.mainloop()
