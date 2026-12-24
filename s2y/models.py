from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class Track:
    spotify_id: str
    name: str
    artists: list[str]
    album: str = ""
    duration_ms: int = 0
    isrc: str = ""
    explicit: bool = False
    is_local: bool = False

    @property
    def primary_artist(self) -> str:
        return self.artists[0] if self.artists else ""

    @property
    def label(self) -> str:
        return f"{', '.join(self.artists)} – {self.name}"

    @staticmethod
    def local_id(name: str, artists: list[str]) -> str:
        h = hashlib.sha1(f"{name}|{'|'.join(artists)}".encode("utf-8"), usedforsecurity=False).hexdigest()[:16]
        return f"local:{h}"


@dataclass
class Playlist:
    spotify_id: str
    name: str
    owner: str = ""
    total: int = 0
    snapshot_id: str = ""
    description: str = ""
    owned_by_me: bool = True


@dataclass
class Album:
    spotify_id: str
    name: str
    artists: list[str]
    total_tracks: int = 0
    year: str = ""


@dataclass
class Artist:
    spotify_id: str
    name: str


@dataclass
class Candidate:
    video_id: str
    title: str
    artists: list[str]
    album: str = ""
    duration_s: int | None = None
    video_type: str = ""
    result_type: str = ""
    explicit: bool | None = None
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "video_id": self.video_id,
            "title": self.title,
            "artists": self.artists,
            "album": self.album,
            "duration_s": self.duration_s,
            "video_type": self.video_type,
            "result_type": self.result_type,
            "explicit": self.explicit,
            "score": round(self.score, 1),
            "reasons": self.reasons,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Candidate":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})

    @property
    def kind(self) -> str:
        return {
            "MUSIC_VIDEO_TYPE_ATV": "oficjalne audio",
            "MUSIC_VIDEO_TYPE_OMV": "oficjalny teledysk",
            "MUSIC_VIDEO_TYPE_UGC": "film użytkownika",
            "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC": "oficjalne",
        }.get(self.video_type or "", self.video_type or "?")
