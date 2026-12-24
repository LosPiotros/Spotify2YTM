"""Smart track matching: Spotify track -> best YouTube Music video.

Scoring (0-100):
  title similarity (version tags stripped)  up to 40
  artist similarity                         up to 25
  duration difference                       up to 20 (heavy penalty when far off)
  album match                               up to  5
  source type: official audio (ATV) +10, official music video (OMV) +7, user upload +0
Penalties:
  candidate is cover / karaoke / sped up / slowed / nightcore / 8D / reverb ...  -45
  version mismatch (remix, live, acoustic, demo, instrumental ...)              -22
  soft mismatch (remaster, mono, radio edit ...)                                -3
  lyric video / visualiser when an audio version could exist                    -6
Gates: very different title or artist caps the score so it lands in "review".
"""

from __future__ import annotations

import logging
import re
import time
import unicodedata
from difflib import SequenceMatcher

from .models import Candidate, Track

log = logging.getLogger(__name__)

# tags that mean "not the original recording" - never auto-pick unless the Spotify track has it
BAD_TAGS = {
    "cover": r"\bcover(ed)?\b|\bcovers\b",
    "karaoke": (
        r"\bkaraoke\b|\bin the style of\b|\b(made )?famous by\b|\bmade popular by\b|\bpopularized by\b"
        r"|\boriginally (performed|by)\b|\bas performed by\b|\bsing along\b|\bsingalong\b"
    ),
    "sped up": r"\bsped\s*up\b|\bspeed\s*up\b|\bspedup\b|\bfast(er)? version\b",
    "slowed": r"\bslowed\b|\bslow(ed)?\s*(\+|and|&)\s*reverb\b",
    "reverb": r"\breverb\b",
    "nightcore": r"\bnightcore\b",
    "8d": r"\b8d\b|\b16d\b",
    "bass boosted": r"\bbass\s*boost(ed)?\b",
    "tribute": r"\btribute\b",
    "reaction": r"\breact(ion|s)?\b",
    "tutorial": r"\btutorial\b|\blesson\b|\bhow to play\b|\bchords\b|\btabs?\b",
    "loop": r"\b(1|one|10)\s*hours?\b|\bloop(ed)?\b",
    "mashup": r"\bmash\s*up\b",
    "parody": r"\bparody\b",
}
# tags describing a different version - must agree between Spotify and candidate
VERSION_TAGS = {
    "remix": r"\bremix(ed)?\b|\brmx\b|\b(club|dub|vip)\s*mix\b|\bbootleg\b|\brework\b|\bflip\b",
    "live": (
        r"\blive\b|\bconcert\b|\bon stage\b|\bsession(s)?\b|\bmtv unplugged\b"
        r"|\bspotify (singles?|studio)\b"
    ),
    "acoustic": r"\bacoustic\b|\bunplugged\b",
    "instrumental": r"\binstrumental\b|\bbacking track\b|\bkaraoke version\b",
    "a cappella": r"\ba\s*capp?ella\b|\bvocals? only\b",
    "demo": r"\bdemo\b",
    "extended": r"\bextended\b",
    "piano": r"\bpiano (version|cover)\b",
    "orchestral": r"\borchestral\b|\bsymphonic\b",
    "re-recorded": r"\bre-?recorded\b|\b\w+'s version\b",
    "edit": r"\bvip edit\b|\bclub edit\b",
}
SOFT_TAGS = {
    "remaster": r"\bremaster(ed)?\b",
    "mono": r"\bmono\b",
    "radio edit": r"\bradio (edit|version|mix)\b",
    "single version": r"\bsingle (version|edit)\b",
    "deluxe": r"\bdeluxe\b|\bbonus track\b|\banniversary\b",
}
LYRIC_RE = re.compile(r"\blyrics?\b|\blyric video\b|\btekst\b|\bletra\b|\bvisuali[sz]er\b", re.I)
NOISE_RE = re.compile(
    r"\b(official|oficjalny|music|video|audio|teledysk|clip|hd|hq|4k|mv|m/v|full|version|lyrics?|lyric|"
    r"visuali[sz]er|explicit|clean|original|mix|out now|premiere|color coded)\b",
    re.I,
)
FEAT_RE = re.compile(r"[\(\[]?\b(feat\.?|ft\.?|featuring|with|prod\.?( by)?)\s[^\)\]\-]*[\)\]]?", re.I)
BRACKETS_RE = re.compile(r"[\(\[\{【].*?[\)\]\}】]")
DASH_SUFFIX_RE = re.compile(r"\s[-–—]\s(.*)$")
PIPE_SUFFIX_RE = re.compile(r"\s[|｜]\s?.*$")  # "Title | Oficjalny odsłuch", "Title | bit: Dj X"
HASHTAG_RE = re.compile(r"#\w+")

_COMPILED = {k: re.compile(v, re.I) for d in (BAD_TAGS, VERSION_TAGS, SOFT_TAGS) for k, v in d.items()}


def strip_accents(s: str) -> str:
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def norm(s: str) -> str:
    s = strip_accents(s or "").lower().replace("&", " and ").replace("$", "s")
    s = re.sub(r"[’'`´]", "", s)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def tags_of(text: str, group: dict) -> set[str]:
    return {k for k in group if _COMPILED[k].search(text or "")}


def base_title(title: str, artists: list[str] | None = None) -> str:
    """Title without version info, feat. credits, "(Official Video)", "Artist - " prefixes."""
    t = title or ""
    if artists:  # "Artist - Title" (typical for videos)
        m = re.match(r"^(.*?)\s[-–—]\s(.+)$", t)
        if m and any(norm(a) and norm(a) in norm(m.group(1)) for a in artists):
            t = m.group(2)
    t = HASHTAG_RE.sub(" ", t)
    t = PIPE_SUFFIX_RE.sub("", t)
    t = FEAT_RE.sub(" ", t)
    t = BRACKETS_RE.sub(" ", t)
    m = DASH_SUFFIX_RE.search(t)  # "Title - Remastered 2011" / "Title - Live"
    if m and (
        tags_of(m.group(1), VERSION_TAGS)
        or tags_of(m.group(1), SOFT_TAGS)
        or NOISE_RE.search(m.group(1))
        or re.search(r"\b(19|20)\d\d\b", m.group(1))
    ):
        t = t[: m.start()]
    t = NOISE_RE.sub(" ", t) if len(norm(NOISE_RE.sub(" ", t))) >= 2 else t
    return norm(t) or norm(title)


def ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    plain = SequenceMatcher(None, a, b).ratio()
    ta, tb = set(a.split()), set(b.split())
    inter = " ".join(sorted(ta & tb))
    ra = (inter + " " + " ".join(sorted(ta - tb))).strip()
    rb = (inter + " " + " ".join(sorted(tb - ta))).strip()
    token_set = max(
        SequenceMatcher(None, inter, ra).ratio() if inter else 0,
        SequenceMatcher(None, inter, rb).ratio() if inter else 0,
        SequenceMatcher(None, ra, rb).ratio(),
    )
    # token_set over-rewards tiny subsets ("love" vs "love me do"), so blend
    return max(plain, 0.6 * token_set + 0.4 * plain)


_CHANNEL_NOISE = re.compile(r"\s*(-\s*topic|vevo|official|oficjalny|tv|music|records?|channel)\s*$", re.I)


def clean_artist(a: str) -> str:
    a = a or ""
    for _ in range(2):
        a = _CHANNEL_NOISE.sub("", a)
    return norm(a)


def artist_score(src: list[str], cand: list[str], cand_title: str) -> float:
    s = [clean_artist(a) for a in src if a]
    c = [clean_artist(a) for a in cand if a]
    if not s:
        return 0.5
    best_primary = max((ratio(s[0], x) for x in c), default=0.0)
    # uploaded under another credited artist (e.g. Spotify lists a crew first, YouTube the rapper):
    # only the candidate's MAIN artist counts - one shared guest does not make it the same song
    if c and any(ratio(o, c[0]) >= 0.9 for o in s[1:]):
        best_primary = max(best_primary, 0.85)
    # artist named in the video title, e.g. UGC upload "Artist - Song"
    title_n = norm(cand_title)
    if s[0] and s[0] in title_n:
        best_primary = max(best_primary, 0.9)
    joined = " ".join(c)
    if s[0] and joined and s[0] in joined:
        best_primary = max(best_primary, 0.95)
    others = s[1:]
    if others:
        hits = sum(1 for o in others if o in joined or o in title_n or any(ratio(o, x) > 0.85 for x in c))
        bonus = hits / len(others)
        return min(1.0, 0.85 * best_primary + 0.15 * bonus) if best_primary < 1 else 1.0
    return best_primary


# Bump whenever scoring changes: cached automatic decisions are then re-scored (offline, no new search).
# History: 1 = v1.0.0; 2 = UGC from a foreign channel never auto-accepted;
# 3 = title with extra/missing words penalised unless the length matches, the candidate's main artist may be
#     any credited artist, "| ..." suffixes and #hashtags ignored, Spotify Singles/Studio = live version
#     (all from the user's 2008 liked songs, 2026-12-24).
MATCHER_VERSION = 3

# "Bandyta" vs "Brat Bandyta", "Crime Story" vs "Story": one title is the other plus words -> usually a
# different song. Seen on live data: the wrong one won through the +10 official-audio bonus.
TITLE_EXTRA_WORDS_PENALTY = 12

# A user upload (UGC) whose channel is not the artist is never accepted automatically: it goes to
# manual review (default band 55-80). Found on live data: "Michael Bibi - Hanging Tree (Original Mix)"
# uploaded by a random channel scored 82.5 because the artist name appears in the video title.
# A penalty (not only a cap) keeps the ranking between such uploads; the cap is a safety net.
UGC_FOREIGN_CHANNEL_PENALTY = 12
UGC_FOREIGN_CHANNEL_CAP = 78


def title_words_differ(src: str, cand: str, artists: list[str], src_raw: str = "", cand_raw: str = "") -> bool:
    """True when one cleaned title is the other plus extra words that the other title does not contain at
    all, not even in brackets. Artist names in a video title ("Sobel 'Impreza'") are not extra words, and
    "5 lurar - helt sommrade" vs "5 lurar (helt sommrade)" is the same song."""
    artist_words = {w for a in artists for w in norm(a).split()}
    ts = set(src.split())
    tc = set(cand.split()) - (artist_words - ts)
    if not ts or not tc or ts == tc:
        return False
    if ts < tc:
        return not (tc - ts) <= set(norm(src_raw).split())
    if tc < ts:
        return not (ts - tc) <= set(norm(cand_raw).split())
    return False


_FAN_CHANNEL_RE = re.compile(r"(^|[\s_])(fan|fans|fanpage|fanclub)($|[\s_])", re.I)


def channel_is_artist(src: list[str], cand: list[str]) -> bool:
    s = clean_artist(src[0]) if src and src[0] else ""
    if not s:
        return False
    # "s1sco_fan" contains the artist name but is a fan's channel (live data 2026-12-24)
    return any(
        x and not _FAN_CHANNEL_RE.search(x) and (ratio(s, x) >= 0.85 or s in x) for x in (clean_artist(a) for a in cand)
    )


def score_candidate(track: Track, cand: Candidate) -> Candidate:
    reasons: list[str] = []
    src_full = f"{track.name} {track.album}" if track.album else track.name
    src_title_tags = track.name
    cand_full = f"{cand.title} {cand.album}"

    src_bt, cand_bt = base_title(track.name), base_title(cand.title, track.artists)
    t_sim = ratio(src_bt, cand_bt)
    a_sim = artist_score(track.artists, cand.artists, cand.title)
    score = 40 * t_sim + 25 * a_sim
    reasons.append(f"tytuł {t_sim:.2f}")
    reasons.append(f"wykonawca {a_sim:.2f}")

    # duration
    if cand.duration_s and track.duration_ms:
        diff = abs(cand.duration_s - track.duration_ms / 1000)
        if diff <= 2:
            d = 20
        elif diff <= 5:
            d = 17
        elif diff <= 10:
            d = 12
        elif diff <= 20:
            d = 5
        elif diff <= 45:
            d = 0
        else:
            d = -15
        score += d
        reasons.append(f"czas Δ{diff:.0f}s")
    else:
        score += 8
        reasons.append("czas ?")

    if track.album and cand.album and ratio(norm(track.album), norm(cand.album)) >= 0.85:
        score += 5
        reasons.append("album ✓")

    vt = cand.video_type or ""
    if vt == "MUSIC_VIDEO_TYPE_ATV":
        score += 10
        reasons.append("oficjalne audio")
    elif vt in ("MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC"):
        score += 7
        reasons.append("oficjalny teledysk")
    elif vt == "MUSIC_VIDEO_TYPE_UGC":
        reasons.append("upload użytkownika")

    # version / quality tags (title only for Spotify - album names like "Live at X" are handled too)
    s_bad = tags_of(src_title_tags, BAD_TAGS) | (tags_of(track.album, BAD_TAGS) & {"cover", "karaoke"})
    c_bad = tags_of(cand.title, BAD_TAGS)
    for tag in c_bad - s_bad:
        score -= 45
        reasons.append(f"✗ {tag}")
    s_ver = tags_of(src_full, VERSION_TAGS)
    c_ver = tags_of(cand_full, VERSION_TAGS)
    for tag in s_ver ^ c_ver:
        score -= 22
        reasons.append(f"✗ wersja: {tag} {'brak' if tag in s_ver else 'nadmiarowa'}")
    s_soft, c_soft = tags_of(src_full, SOFT_TAGS), tags_of(cand_full, SOFT_TAGS)
    for tag in s_soft ^ c_soft:
        score -= 3
        reasons.append(f"~ {tag}")

    # extra words with the same length are usually credits ("Dj Urlich", a crew name), not another song
    same_length = bool(cand.duration_s and track.duration_ms and abs(cand.duration_s - track.duration_ms / 1000) <= 2)
    if not same_length and title_words_differ(src_bt, cand_bt, track.artists, track.name, cand.title):
        score -= TITLE_EXTRA_WORDS_PENALTY
        reasons.append("✗ tytuł: inne słowa")

    if LYRIC_RE.search(cand.title) and not LYRIC_RE.search(track.name):
        score -= 6
        reasons.append("film z tekstem")
    if cand.explicit is not None and track.explicit != cand.explicit:
        score -= 2
        reasons.append("explicit≠")

    # gates
    if t_sim < 0.55:
        score = min(score, 45)
        reasons.append("⚠ inny tytuł")
    if a_sim < 0.45:
        score = min(score, 60)
        reasons.append("⚠ inny wykonawca")
    if vt == "MUSIC_VIDEO_TYPE_UGC" and not channel_is_artist(track.artists, cand.artists):
        score = min(score - UGC_FOREIGN_CHANNEL_PENALTY, UGC_FOREIGN_CHANNEL_CAP)
        reasons.append("⚠ upload z obcego kanału")

    cand.score = max(0.0, min(100.0, score))
    cand.reasons = reasons
    return cand


def _from_result(r: dict) -> Candidate | None:
    vid = r.get("videoId")
    if not vid:
        return None
    return Candidate(
        video_id=vid,
        title=r.get("title") or "",
        artists=[a.get("name", "") for a in (r.get("artists") or []) if a.get("name")],
        album=((r.get("album") or {}).get("name") or ""),
        duration_s=r.get("duration_seconds"),
        video_type=r.get("videoType") or "",
        result_type=r.get("resultType") or "",
        explicit=r.get("isExplicit"),
    )


class Matcher:
    """Searches YouTube Music (public search, no quota) and ranks candidates."""

    def __init__(
        self, searcher, auto_accept: float = 80.0, review: float = 55.0, retries: int = 3, delay_s: float = 0.3
    ):
        self.searcher = searcher  # object with .search(query, filter, limit) -> list[dict]
        self.auto_accept = auto_accept
        self.review = review
        self.retries = retries
        self.delay_s = delay_s

    def _search(self, query: str, flt: str, limit: int = 10) -> list[dict]:
        delay = 1.5
        for attempt in range(self.retries):
            try:
                time.sleep(self.delay_s)
                return self.searcher.search(query, filter=flt, limit=limit) or []
            except Exception as exc:  # network hiccup / temporary block
                log.warning("Search failed (%s) '%s' attempt %d: %s", flt, query, attempt + 1, exc)
                time.sleep(delay)
                delay *= 2.5
        return []

    def queries(self, track: Track) -> list[tuple[str, str]]:
        clean = FEAT_RE.sub(" ", track.name)
        clean = re.sub(r"\s+", " ", clean).strip()
        artists = " ".join(track.artists[:2])
        version_hint = " ".join(tags_of(track.name, VERSION_TAGS))
        q1 = f"{track.primary_artist} {clean}"
        q2 = f"{artists} {base_title(track.name)} {version_hint}".strip()
        q3 = f"{track.primary_artist} {base_title(track.name)} {track.album}".strip()
        return [(q1, "songs"), (q2, "songs"), (q1, "videos"), (q3, "songs"), (q2, "videos")]

    def match(self, track: Track, custom_query: str | None = None) -> tuple[str, list[Candidate]]:
        """Returns (status, ranked candidates). status: auto | review | notfound."""
        seen: dict[str, Candidate] = {}
        plan = [(custom_query, "songs"), (custom_query, "videos")] if custom_query else self.queries(track)
        done_q = set()
        for q, flt in plan:
            if (q, flt) in done_q or not q.strip():
                continue
            done_q.add((q, flt))
            for r in self._search(q, flt):
                c = _from_result(r)
                if c and c.video_id not in seen:
                    seen[c.video_id] = score_candidate(track, c)
            best = max((c.score for c in seen.values()), default=0)
            # stop early when we already have an excellent official match
            if best >= max(self.auto_accept + 8, 90) and not custom_query:
                break
        return self._classify(sorted(seen.values(), key=lambda c: c.score, reverse=True)[:8])

    def rescore(self, track: Track, cands: list[Candidate]) -> tuple[str, list[Candidate]]:
        """Re-rank already found candidates with the current scoring (no search)."""
        return self._classify(sorted((score_candidate(track, c) for c in cands), key=lambda c: c.score, reverse=True))

    def _classify(self, ranked: list[Candidate]) -> tuple[str, list[Candidate]]:
        if not ranked:
            return "notfound", []
        top = ranked[0]
        if top.score >= self.auto_accept:
            return "auto", ranked
        if top.score >= self.review:
            return "review", ranked
        return "notfound", ranked
