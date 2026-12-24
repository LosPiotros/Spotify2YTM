"""Matcher quality report: false positives / false negatives, kept apart from "how much was found at all".

  .venv\\Scripts\\python tools\\matcher_report.py            report on the local database (read-only)
  .venv\\Scripts\\python tools\\matcher_report.py --corpus   report on the public regression corpus
  add --details to list the affected songs (printed on screen only, never saved)

Measures (local database):
  found at all     - songs with at least one candidate above the "review" threshold
  auto rate        - songs accepted automatically
  auto precision   - of the automatic decisions that a person has checked, how many were right
  false positives  - automatic choice != the song the person chose (or the person rejected all)
  false negatives  - the person's choice was among the candidates but the matcher did not accept it
Ground truth = decisions a person made: "manual" (approved / picked a video) and "rejected" in the database,
plus optional %APPDATA%\\Spotify2YTM\\matcher_labels.json {"spotify_id": "video_id" or null}.
The database is opened read-only; nothing is changed or sent anywhere.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from s2y.config import DATA_DIR, DB_PATH, Settings  # noqa: E402
from s2y.matcher import Matcher  # noqa: E402
from s2y.models import Candidate, Track  # noqa: E402


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:5.1f}%" if b else "   – "


def corpus_report(details: bool) -> int:
    from matcher_corpus import CASES, outcome

    m = Matcher(None, delay_s=0)
    res = Counter()
    by_cat: dict[str, Counter] = {}
    for case in CASES:
        status, ranked = m.rescore(case.track, list(case.cands))
        o = outcome(case, status, ranked)
        res[o] += 1
        by_cat.setdefault(case.category, Counter())[o] += 1
        if details and o in ("FP", "MISS"):
            print(f"  {o}: [{case.category}] {case.name}")
    with_right = sum(1 for c in CASES if c.correct)
    print(f"Regression corpus: {len(CASES)} cases ({with_right} with a right song, {len(CASES) - with_right} without)")
    print(f"  auto precision   {pct(res['TP'], res['TP'] + res['FP'])}   (TP {res['TP']}, FP {res['FP']})")
    print(f"  auto recall      {pct(res['TP'], with_right)}   (right song accepted automatically)")
    print(f"  found at all     {pct(res['TP'] + res['REVIEW'], with_right)}   (auto + offered for review)")
    print(f"  rejected right   {pct(res['TN'], len(CASES) - with_right)}   (no right song -> nothing accepted)")
    for cat, cnt in by_cat.items():
        print(f"    {cat:36} " + " ".join(f"{k}={v}" for k, v in sorted(cnt.items())))
    return 1 if res["FP"] or res["MISS"] else 0


def db_report(details: bool) -> int:
    if not DB_PATH.exists():
        print("No local database yet.")
        return 0
    s = Settings.load()
    m = Matcher(None, auto_accept=s.auto_accept_score, review=s.review_score, delay_s=0)
    con = sqlite3.connect(f"{DB_PATH.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT t.*, m.status, m.video_id, m.candidates FROM matches m JOIN tracks t USING(spotify_id)"
    ).fetchall()
    con.close()
    labels_path = DATA_DIR / "matcher_labels.json"
    labels: dict = json.loads(labels_path.read_text(encoding="utf-8")) if labels_path.exists() else {}

    status = Counter(r["status"] for r in rows)
    kinds = Counter()
    found = 0
    truth: dict[str, str | None] = {}
    for r in rows:
        cands = [Candidate.from_dict(c) for c in json.loads(r["candidates"] or "[]")]
        if any(c.score >= m.review for c in cands):
            found += 1
        if r["status"] == "auto" and cands:
            kinds[cands[0].kind] += 1
        if r["status"] == "manual" and r["video_id"]:
            truth[r["spotify_id"]] = r["video_id"]
        elif r["status"] == "rejected":
            truth[r["spotify_id"]] = None
    truth.update(labels)

    n = len(rows)
    print(f"Local database: {n} matched songs")
    for k in ("auto", "manual", "review", "notfound", "rejected"):
        print(f"  {k:9} {status[k]:6}  {pct(status[k], n)}")
    print(f"  found at all (a candidate >= {m.review:.0f})   {found:6}  {pct(found, n)}")
    print("  automatic matches by kind: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common()))

    # accuracy: re-score stored candidates the way the matcher would decide now, compare with a person's choice
    tp = fp = fn = review_ok = 0
    shown = []
    by_id = {r["spotify_id"]: r for r in rows}
    for sid, right in truth.items():
        r = by_id.get(sid)
        if not r:
            continue
        track = Track(sid, r["name"], json.loads(r["artists"] or "[]"), r["album"] or "", r["duration_ms"] or 0)
        cands = [Candidate.from_dict(c) for c in json.loads(r["candidates"] or "[]")]
        st, ranked = m.rescore(track, cands)
        top = ranked[0].video_id if ranked else None
        if st == "auto":
            if top == right:
                tp += 1
            else:
                fp += 1
                shown.append(("FP", r["name"], r["artists"]))
        elif right and any(c.video_id == right for c in ranked):
            fn += 1
            review_ok += st == "review"
            shown.append(("FN", r["name"], r["artists"]))
    checked = len([s for s in truth if s in by_id])
    print(f"\nChecked by a person: {checked} songs (manual / rejected decisions + matcher_labels.json)")
    if checked:
        print(f"  auto precision   {pct(tp, tp + fp)}   (right {tp}, wrong = false positives {fp})")
        print(f"  false negatives  {fn}   (right song among candidates but not accepted; {review_ok} were in review)")
    else:
        print("  No checked decisions yet: precision cannot be measured. Review songs in step 4 of the wizard,")
        print("  or list checked songs in matcher_labels.json.")
    if details:
        for kind, name, artists in shown:
            print(f"  {kind}: {name} – {', '.join(json.loads(artists or '[]'))}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--corpus", action="store_true", help="report on the public regression corpus")
    ap.add_argument("--details", action="store_true", help="list affected songs (screen only)")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    return corpus_report(a.details) if a.corpus else db_report(a.details)


if __name__ == "__main__":
    raise SystemExit(main())
