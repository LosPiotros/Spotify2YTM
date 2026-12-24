<div align="center">

<img src="docs/screenshots/hero.png" alt="Spotify2YTM – move your Spotify library to YouTube Music" width="100%">

# Spotify2YTM

**Move your whole Spotify library to YouTube Music, and get the right versions of your songs.**<br>
A free, local Windows app. No subscriptions, no middleman servers, no passwords stored in plain text.

[![CI](https://github.com/LosPiotros/Spotify2YTM/actions/workflows/ci.yml/badge.svg)](https://github.com/LosPiotros/Spotify2YTM/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-F2B544.svg)](LICENSE)
![Windows 11](https://img.shields.io/badge/Windows-11-2A2133.svg)
![Python 3.14](https://img.shields.io/badge/Python-3.14-2A2133.svg)
![Languages](https://img.shields.io/badge/languages-6-2A2133.svg)

[Features](#-features) · [Screenshots](#-how-it-works) · [Quick start](#-quick-start) · [Privacy](#-privacy--security) · [FAQ](#-faq) · 🇵🇱 [Po polsku](docs/README.pl.md)

</div>

---

## ✨ Features

| | |
|---|---|
| 🎯 **Careful matching** | Prefers the official audio, then the official video. Covers, karaoke, *sped up*, *slowed + reverb*, nightcore and 8D edits are rejected. Live, remix and acoustic versions must match the original. |
| 🙋 **You decide on doubtful songs** | Uncertain matches wait in a review screen. Listen to the candidates, pick one, search by hand or paste a link. Nothing doubtful is added on its own. |
| 🔁 **No duplicates, resumable** | Pause, stop, close the app or lose the connection: the next run continues where it stopped and never adds a song twice. |
| 📐 **Order and names kept** | Playlists keep their Spotify names and song order. Liked Songs are liked oldest-first, so *recently liked* on YouTube Music matches Spotify. |
| 📚 **The whole library** | Playlists (also ones you follow), Liked Songs, saved albums and followed artists. |
| 🌍 **6 languages** | Polski, English, Deutsch, Español, Français, Українська. The app starts in your Windows language. |
| 🧰 **Extras** | Daily background sync of new liked songs, CSV/JSON export, library comparison, statistics, database backup with one-click restore, and a command-line mode. |

> Tested on a real library of about 2,000 liked songs: **99% found, 95.6% matched automatically**. On a test set of tricky cases (covers, remixes, karaoke, radio edits, fan uploads) it accepted **no wrong song automatically**.

## 🖼 How it works

Four steps, one window.

<table>
<tr>
<td width="50%"><b>1 · Connect your accounts</b><br><sub>Sign in on the Spotify and YouTube websites. The app never sees your passwords.</sub><br><br><img src="docs/screenshots/en-1-connect.png" alt="Connect accounts"></td>
<td width="50%"><b>2 · Choose what to move</b><br><sub>Liked songs, playlists, albums and artists. Run it again any time: nothing is added twice.</sub><br><br><img src="docs/screenshots/en-2-choose.png" alt="Choose music"></td>
</tr>
<tr>
<td width="50%"><b>3 · Watch it transfer</b><br><sub>Live progress. Pause, stop or close the app whenever you want: progress is saved as you go.</sub><br><br><img src="docs/screenshots/en-3-transfer.png" alt="Transfer in progress"></td>
<td width="50%"><b>4 · Review the doubtful ones</b><br><sub>Compare candidates, listen, approve or skip. Approved songs go in at their right place.</sub><br><br><img src="docs/screenshots/en-5-review.png" alt="Review uncertain matches"></td>
</tr>
</table>

<details>
<summary><b>The summary screen when a transfer finishes</b></summary>
<br>
<img src="docs/screenshots/en-4-done.png" alt="Transfer finished" width="80%">
</details>

<sub>All screenshots come from the app's demo mode (`tools/demo_screenshots.py`), which uses a sample library and fake accounts.</sub>

## 🚀 Quick start

**You need:** Windows 11 and a Spotify account with **Premium**. Spotify requires Premium for the free developer app below.

1. **Download `Spotify2YTM.exe`** from the [latest release](https://github.com/LosPiotros/Spotify2YTM/releases/latest). Nothing to install: it is one file.
   Windows may warn *"Windows protected your PC"* because the file is not code-signed: click **More info → Run anyway**.
2. **Create your free Spotify app** at [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) → **Create app**:
   - Redirect URI: `http://127.0.0.1:8888/callback` (exactly like this, then **Add**)
   - tick **Web API**, save, then copy the **Client ID** from *Settings* (no secret needed).
3. **Start `Spotify2YTM.exe`.**
4. **Connect:** paste the Client ID and click **Connect Spotify**. For YouTube Music:
   - **Firefox** (and LibreWolf, Waterfox, Zen, Floorp): one click on **Connect via Firefox**;
   - **Chrome, Edge, Brave, Opera:** follow the 5-step guide in the app (copy the request headers once).
5. **Pick your music and press Transfer.** New playlists are created as **private**.

<details>
<summary>Prefer running from source?</summary>

Install [Python 3.14](https://www.python.org/downloads/) (tick *Add python.exe to PATH*), download this repository
(**Code → Download ZIP**), unzip it and double-click `start.bat`. The first start installs what's needed.
</details>

Want more detail? The [full guide in Polish](docs/README.pl.md) covers every option, the official YouTube Data API mode, troubleshooting and the command line.

## 🔒 Privacy & security

- **Everything runs on your PC.** There is no server in between: the app talks to Spotify and YouTube directly.
- **Official Spotify login** (OAuth with PKCE). The sign-in callback only listens on `127.0.0.1`.
- **Secrets are encrypted** with Windows DPAPI and tied to your Windows account. Your data lives in `%APPDATA%\Spotify2YTM`, never in this folder.
- **Logs mask** tokens, cookies and authorization headers automatically.
- **No browser security is bypassed.** One-click YouTube login reads only `youtube.com` cookies from Firefox. Chromium browsers protect their cookies with App-Bound Encryption, and the app respects that and asks you to copy headers instead.
- **Searching needs no account.** Songs are found through the public YouTube Music search, and only the final writes (create a playlist, add songs, like) use your account.

## ❓ FAQ

<details>
<summary><b>Is it really free?</b></summary>

Yes. The app, its libraries and the APIs it uses are free. The only requirement outside the app is Spotify Premium for the owner of the Spotify developer app (a Spotify rule since February 2026).
</details>

<details>
<summary><b>How long does it take?</b></summary>

About 50 songs per minute, because searching YouTube Music is the slow part. A library of 2,000 songs takes roughly 40 minutes. You can stop at any time and continue later without losing progress.
</details>

<details>
<summary><b>What about songs that are not on YouTube Music?</b></summary>

They are listed as *not found*, and nothing wrong is added instead. You can search for them by hand or paste a YouTube link in the review screen.
</details>

<details>
<summary><b>Can I run it again after adding songs on Spotify?</b></summary>

Yes. Only new songs are added, and they go in at their Spotify position. You can also turn on **Daily sync** so Windows does it for you once a day.
</details>

<details>
<summary><b>Which YouTube Music connection is used?</b></summary>

By default, your own logged-in browser session via [ytmusicapi](https://github.com/sigma67/ytmusicapi). This is unofficial, but it supports everything, including albums. Optionally you can use the official YouTube Data API: it has a daily quota of about 195 added songs and cannot save albums.
</details>

<details>
<summary><b>Known limits</b></summary>

- Spotify-made playlists (e.g. *Discover Weekly*) can't be read through the API. Copy them into a playlist of your own first.
- Playlist folders don't exist in the API, so playlists arrive as a flat list.
- Songs removed from Spotify (greyed out) can't be transferred. Their number is shown in the log.
- YouTube Music → Spotify is not supported.
</details>

## 🛠 For developers

```bat
.venv\Scripts\python -m pip install -r requirements-dev.txt
check.bat        :: Ruff, 90+ offline tests with coverage, Bandit, pip-audit, Gitleaks, Desloppify
```

All tests run offline with fake Spotify and YouTube services, in temporary folders. See [DEVELOPMENT.md](DEVELOPMENT.md) for the tools, the matcher regression set, the benchmarks, the architecture and the design rules (Polish).

<div align="center">
<br>
<img src="docs/screenshots/languages.png" alt="The app in six languages" width="100%">
<br><br>

**[MIT License](LICENSE)** · Not affiliated with, endorsed by or connected to Spotify or Google/YouTube.<br>
Spotify and YouTube Music are trademarks of their respective owners.

</div>
