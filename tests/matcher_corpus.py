"""Matcher regression corpus: realistic search results for well-known public songs (no user data).

Every case lists what YouTube Music could return and which candidate is the right song ("correct"),
or None when no candidate is right (then the matcher must not accept anything automatically).
need_auto=True: the right song must be accepted automatically (an obvious case); False: sending it to
manual review is acceptable (a genuinely ambiguous case), accepting a WRONG one never is.
Used by tests/test_matcher_regression.py and tools/matcher_report.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from s2y.models import Candidate, Track

ATV, OMV, UGC = "MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_UGC"


def c(vid, title, artists, dur, vt=ATV, album=""):
    return Candidate(vid, title, list(artists), album, dur, vt, "song" if vt == ATV else "video")


@dataclass
class Case:
    category: str
    name: str
    track: Track
    cands: list[Candidate]
    correct: str | None
    need_auto: bool = True
    note: str = ""
    tags: list[str] = field(default_factory=list)


def t(name, artists, album="", dur_s=200, isrc=""):
    return Track("x", name, list(artists), album, dur_s * 1000, isrc)


CASES: list[Case] = [
    # ------------------------------------------------------------------ similar titles
    Case(
        "similar titles",
        "same title, other artist",
        t("Hello", ["Adele"], "25", 295),
        [
            c("lr", "Hello", ["Lionel Richie"], 248, album="Can't Slow Down"),
            c("ad", "Hello", ["Adele"], 296, album="25"),
        ],
        "ad",
    ),
    Case(
        "similar titles",
        "title is part of a longer title",
        t("Numb", ["Linkin Park"], "Meteora", 185),
        [
            c("enc", "Numb / Encore", ["JAY-Z", "Linkin Park"], 205),
            c("numb", "Numb", ["Linkin Park"], 186, album="Meteora"),
        ],
        "numb",
    ),
    Case(
        "similar titles",
        "only a longer, different song exists",
        t("Yesterday", ["The Beatles"], "Help!", 125),
        [c("once", "Yesterday Once More", ["Carpenters"], 233)],
        None,
    ),
    Case(
        "similar titles",
        "extra word makes another song",
        t("Story", ["Artist X"], "", 180),
        [c("crime", "Crime Story", ["Artist X"], 200)],
        None,
        note="v3 rule (live data: 'Crime Story' vs 'Story')",
    ),
    # ------------------------------------------------------------------ multiple artists
    Case(
        "multiple artists",
        "duet, both credited",
        t("Under Pressure", ["Queen", "David Bowie"], "Hot Space", 248),
        [c("up", "Under Pressure", ["Queen", "David Bowie"], 249, album="Hot Space")],
        "up",
    ),
    Case(
        "multiple artists",
        "YouTube credits only the main artist",
        t("Stay", ["The Kid LAROI", "Justin Bieber"], "F*CK LOVE 3", 141),
        [c("stay", "Stay", ["The Kid LAROI"], 142)],
        "stay",
    ),
    Case(
        "multiple artists",
        "official video titled 'A, B - Song'",
        t("Señorita", ["Shawn Mendes", "Camila Cabello"], "Señorita", 191),
        [c("sen", "Shawn Mendes, Camila Cabello - Señorita", ["Shawn Mendes"], 205, OMV)],
        "sen",
        need_auto=False,
    ),
    Case(
        "multiple artists",
        "feat. in the title on one side only",
        t(
            "Get Lucky (feat. Pharrell Williams and Nile Rodgers)",
            ["Daft Punk", "Pharrell Williams", "Nile Rodgers"],
            "Random Access Memories",
            369,
        ),
        [c("gl", "Get Lucky", ["Daft Punk", "Pharrell Williams", "Nile Rodgers"], 369, album="Random Access Memories")],
        "gl",
    ),
    # ------------------------------------------------------------------ cover / remix / live / karaoke / sped up
    Case(
        "cover/remix/live/karaoke/sped up",
        "famous song, only covers by other artists",
        t("Hallelujah", ["Jeff Buckley"], "Grace", 414),
        [c("ptx", "Hallelujah", ["Pentatonix"], 268), c("pia", "Hallelujah (Piano Cover)", ["Piano Covers"], 300)],
        None,
    ),
    Case(
        "cover/remix/live/karaoke/sped up",
        "original beats a remix",
        t("Levitating", ["Dua Lipa"], "Future Nostalgia", 203),
        [
            c("rmx", "Levitating (feat. DaBaby) (Remix)", ["Dua Lipa", "DaBaby"], 203),
            c("lev", "Levitating", ["Dua Lipa"], 203, album="Future Nostalgia"),
        ],
        "lev",
    ),
    Case(
        "cover/remix/live/karaoke/sped up",
        "remastered studio version beats a live one",
        t("Wonderwall", ["Oasis"], "(What's The Story) Morning Glory?", 258),
        [
            c("live", "Wonderwall (Live at Knebworth)", ["Oasis"], 270),
            c("rm", "Wonderwall (Remastered)", ["Oasis"], 259),
        ],
        "rm",
    ),
    Case(
        "cover/remix/live/karaoke/sped up",
        "only karaoke exists",
        t("Someone Like You", ["Adele"], "21", 285),
        [c("k", "Someone Like You (Karaoke Version)", ["Sing King"], 287)],
        None,
    ),
    Case(
        "cover/remix/live/karaoke/sped up",
        "only sped up / nightcore exists",
        t("Die For You", ["The Weeknd"], "Starboy", 260),
        [
            c("su", "Die For You (Sped Up)", ["The Weeknd"], 208),
            c("nc", "Die For You - Nightcore", ["Nightcore Hub"], 200, UGC),
        ],
        None,
    ),
    Case(
        "cover/remix/live/karaoke/sped up",
        "remix requested, remix found",
        t("Lean On (Remix)", ["Major Lazer"], "", 190),
        [c("orig", "Lean On", ["Major Lazer"], 176), c("rmx", "Lean On (Remix)", ["Major Lazer"], 190)],
        "rmx",
    ),
    Case(
        "cover/remix/live/karaoke/sped up",
        "live requested, only studio found",
        t("Hotel California - Live On MTV, 1994", ["Eagles"], "Hell Freezes Over", 433),
        [c("st", "Hotel California", ["Eagles"], 391)],
        None,
    ),
    # ------------------------------------------------------------------ album vs radio versions
    Case(
        "album/radio versions",
        "Spotify 'Remastered 2011' vs plain title",
        t("Bohemian Rhapsody - Remastered 2011", ["Queen"], "A Night At The Opera", 355),
        [c("br", "Bohemian Rhapsody", ["Queen"], 355, album="A Night At The Opera")],
        "br",
    ),
    Case(
        "album/radio versions",
        "radio edit requested",
        t("Strobe - Radio Edit", ["deadmau5"], "", 213),
        [c("album", "Strobe", ["deadmau5"], 637), c("radio", "Strobe (Radio Edit)", ["deadmau5"], 214)],
        "radio",
    ),
    Case(
        "album/radio versions",
        "album version requested, radio edit is shorter",
        t("Strobe", ["deadmau5"], "For Lack of a Better Name", 637),
        [c("radio", "Strobe (Radio Edit)", ["deadmau5"], 214), c("album", "Strobe", ["deadmau5"], 637)],
        "album",
    ),
    # ------------------------------------------------------------------ bad metadata
    Case(
        "bad metadata",
        "caps, missing accents, extra spaces",
        t("DESPACITO", ["luis fonsi", "daddy yankee"], "", 229),
        [c("d", "Despacito", ["Luis Fonsi", "Daddy Yankee"], 229)],
        "d",
    ),
    Case(
        "bad metadata",
        "Topic channel name",
        t("Rolling in the Deep", ["Adele"], "21", 228),
        [c("r", "Rolling in the Deep", ["Adele - Topic"], 229)],
        "r",
    ),
    Case(
        "bad metadata",
        "VEVO channel name",
        t("Rolling in the Deep", ["Adele"], "21", 228),
        [c("v", "Adele - Rolling in the Deep (Official Music Video)", ["AdeleVEVO"], 235, OMV)],
        "v",
    ),
    Case(
        "bad metadata",
        "YouTube has no duration",
        t("Clocks", ["Coldplay"], "A Rush of Blood to the Head", 307),
        [c("cl", "Clocks", ["Coldplay"], None, album="A Rush of Blood to the Head")],
        "cl",
        need_auto=False,
    ),
    Case(
        "bad metadata",
        "Spotify has no duration",
        t("Clocks", ["Coldplay"], "A Rush of Blood to the Head", 0),
        [c("cl", "Clocks", ["Coldplay"], 307, album="A Rush of Blood to the Head")],
        "cl",
        need_auto=False,
    ),
    Case(
        "bad metadata",
        "same title and artist but 2 minutes longer (another recording)",
        t("Song 2", ["Blur"], "Blur", 122),
        [c("ext", "Song 2", ["Blur"], 250)],
        None,
    ),
    # ------------------------------------------------------------------ fan uploads
    Case(
        "fan uploads",
        "upload by a fan channel",
        t("Cruel Summer", ["Taylor Swift"], "Lover", 178),
        [c("fan", "Taylor Swift - Cruel Summer", ["Taylor Swift Fan"], 178, UGC)],
        None,
        note="v3: a channel with 'fan' in its name is not the artist",
    ),
    Case(
        "fan uploads",
        "upload by a random channel, official audio also there",
        t("Cruel Summer", ["Taylor Swift"], "Lover", 178),
        [
            c("fan", "Taylor Swift - Cruel Summer (Lyrics)", ["lyricsvibes"], 178, UGC),
            c("atv", "Cruel Summer", ["Taylor Swift"], 178, album="Lover"),
        ],
        "atv",
    ),
    Case(
        "fan uploads",
        "only a random upload exists (could be right, must be checked)",
        t("Hanging Tree (Original Mix)", ["Some DJ"], "", 400),
        [c("ugc", "Some DJ - Hanging Tree (Original Mix)", ["Track Monster"], 401, UGC)],
        "ugc",
        need_auto=False,
        note="v2 rule (live data)",
    ),
    # ------------------------------------------------------------------ no ISRC
    Case(
        "no ISRC",
        "track without ISRC",
        t("Seven Nation Army", ["The White Stripes"], "Elephant", 232, isrc=""),
        [c("sna", "Seven Nation Army", ["The White Stripes"], 232, album="Elephant")],
        "sna",
    ),
    Case(
        "no ISRC",
        "track without ISRC, cover ranks first in search",
        t("Seven Nation Army", ["The White Stripes"], "Elephant", 232, isrc=""),
        [
            c("cov", "Seven Nation Army (Cover)", ["Postmodern Jukebox"], 240),
            c("sna", "Seven Nation Army", ["The White Stripes"], 232),
        ],
        "sna",
    ),
]


def outcome(case: Case, status: str, ranked: list[Candidate]) -> str:
    """TP: right song auto-accepted; FP: a wrong song auto-accepted; REVIEW: sent to review (right song
    among the candidates or none correct); MISS: the right song exists but was not offered at all;
    TN: no correct candidate and nothing accepted."""
    top = ranked[0].video_id if ranked else None
    if status == "auto":
        return "TP" if top == case.correct else "FP"
    if case.correct is None:
        return "TN"
    if status == "review" and any(x.video_id == case.correct for x in ranked):
        return "REVIEW"
    return "MISS"
