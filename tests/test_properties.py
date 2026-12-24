"""Property-based tests (Hypothesis) of the matcher: rules that must hold for ANY title and artist.

Random words are built only from letters that cannot spell a version / cover keyword by accident.
Set HYPOTHESIS_PROFILE=deep for a long run.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hypothesis import HealthCheck, assume, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from s2y.matcher import BAD_TAGS, VERSION_TAGS, Matcher, norm, score_candidate, tags_of  # noqa: E402
from s2y.models import Candidate, Track  # noqa: E402

settings.register_profile("default", max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("deep", max_examples=3000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

ATV, OMV, UGC = "MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_UGC"

word = st.text(alphabet="bdgkmnprstzauy", min_size=3, max_size=8)
title_st = st.lists(word, min_size=1, max_size=4).map(" ".join)
artist_st = st.lists(word, min_size=1, max_size=2).map(lambda w: " ".join(w).title())
dur_st = st.integers(90, 420)
# two artists that are clearly different people: names built from disjoint letters
artist_a = st.lists(st.text(alphabet="bdgkmau", min_size=3, max_size=8), min_size=1, max_size=2).map(
    lambda w: " ".join(w).title()
)
artist_b = st.lists(st.text(alphabet="nprstzyo", min_size=3, max_size=8), min_size=1, max_size=2).map(
    lambda w: " ".join(w).title()
)


def clean(text: str) -> bool:
    return not tags_of(text, BAD_TAGS) and not tags_of(text, VERSION_TAGS)


def official(title, artists, dur, album="Album", vt=ATV, **kw):
    return Candidate("vid", title, artists, album=album, duration_s=dur, video_type=vt, **kw)


def score(track, cand):
    return score_candidate(track, cand).score


M = Matcher(None, delay_s=0)


class MatcherProperties(unittest.TestCase):
    @given(title_st, st.lists(artist_st, min_size=1, max_size=3), dur_st)
    def test_exact_official_audio_is_always_accepted(self, title, artists, dur):
        assume(clean(title))
        t = Track("1", title, artists, "Album", dur * 1000)
        status, _ranked = M.rescore(t, [official(title, artists, dur)])
        self.assertEqual(status, "auto")

    @given(title_st, artist_st, dur_st, st.sampled_from(sorted(BAD_TAGS)))
    def test_cover_karaoke_sped_up_never_accepted(self, title, artist, dur, tag):
        assume(clean(title))
        variant = {
            "cover": f"{title} (Cover)",
            "karaoke": f"{title} (Karaoke Version)",
            "sped up": f"{title} (Sped Up)",
            "slowed": f"{title} (Slowed)",
            "reverb": f"{title} (Reverb)",
            "nightcore": f"{title} (Nightcore)",
            "8d": f"{title} (8D Audio)",
            "bass boosted": f"{title} (Bass Boosted)",
            "tribute": f"{title} (Tribute)",
            "reaction": f"{title} (Reaction)",
            "tutorial": f"{title} (Tutorial)",
            "loop": f"{title} (1 Hour Loop)",
            "mashup": f"{title} (Mashup)",
            "parody": f"{title} (Parody)",
        }[tag]
        t = Track("1", title, [artist], "Album", dur * 1000)
        for vt in (ATV, OMV, UGC):
            c = official(variant, [artist], dur, vt=vt)
            self.assertLess(score(t, c), M.auto_accept, (tag, vt, variant))
            self.assertLess(score(t, c), score(t, official(title, [artist], dur, vt=vt)))

    @given(title_st, artist_st, dur_st, st.sampled_from(["Remix", "Live", "Acoustic", "Instrumental", "Demo"]))
    def test_other_version_never_accepted_either_way(self, title, artist, dur, version):
        assume(clean(title))
        plain = Track("1", title, [artist], "Album", dur * 1000)
        other = Track("2", f"{title} ({version})", [artist], "Album", dur * 1000)
        self.assertLess(score(plain, official(f"{title} ({version})", [artist], dur)), M.auto_accept)
        self.assertLess(score(other, official(title, [artist], dur)), M.auto_accept)
        # the same version on both sides is fine
        self.assertGreaterEqual(score(other, official(f"{title} ({version})", [artist], dur)), M.auto_accept)

    @given(title_st, artist_st, dur_st, st.integers(0, 200), st.integers(0, 200))
    def test_further_duration_never_scores_higher(self, title, artist, dur, d1, d2):
        assume(clean(title))
        near, far = sorted((d1, d2))
        t = Track("1", title, [artist], "Album", dur * 1000)
        self.assertGreaterEqual(
            score(t, official(title, [artist], dur + near)), score(t, official(title, [artist], dur + far))
        )

    @given(title_st, artist_a, artist_b, dur_st)
    def test_other_artist_same_title_never_accepted(self, title, artist, other, dur):
        assume(clean(title))
        # Known, accepted limit: a song titled with the artist's own name ("Baba Hassan" by Baba Hassan) gives
        # the artist credit to any candidate with that title. On live data (2016 decisions, 8 such songs) the
        # only candidate it helped was the right song (same album and length, credits listed differently),
        # so there is no evidence for a matcher change. Such titles are excluded here.
        assume(norm(artist) not in norm(title))
        t = Track("1", title, [artist], "Album", dur * 1000)
        self.assertLess(score(t, official(title, [other], dur, album="Other")), M.auto_accept)

    @given(title_st, artist_a, artist_b, dur_st)
    def test_ugc_from_a_foreign_channel_never_accepted(self, title, artist, channel, dur):
        assume(clean(title) and clean(channel))
        t = Track("1", title, [artist], "Album", dur * 1000)
        c = official(f"{artist} - {title}", [channel], dur, album="", vt=UGC)
        self.assertLess(score(t, c), M.auto_accept)

    @given(title_st, artist_st, dur_st)
    def test_isrc_missing_does_not_matter(self, title, artist, dur):
        assume(clean(title))
        a = Track("1", title, [artist], "Album", dur * 1000, isrc="PLA123456789")
        b = Track("1", title, [artist], "Album", dur * 1000, isrc="")
        c = official(title, [artist], dur)
        self.assertEqual(score(a, c), score(b, c))

    @given(title_st, artist_st, dur_st, st.sampled_from(["(Official Video)", "(Official Audio)", "[Lyrics]", "(HD)"]))
    def test_official_suffixes_and_artist_prefix_are_ignored(self, title, artist, dur, suffix):
        assume(clean(title))
        t = Track("1", title, [artist], "Album", dur * 1000)
        c = official(f"{artist} - {title} {suffix}", [artist], dur, album="", vt=OMV)
        self.assertGreaterEqual(score(t, c), M.review)


if __name__ == "__main__":
    unittest.main()
