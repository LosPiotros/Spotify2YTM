"""Common interface for the YouTube write backends."""

from __future__ import annotations

from abc import ABC, abstractmethod


class YouTubeError(RuntimeError):
    pass


class QuotaExceeded(YouTubeError):
    """Daily API quota used up - transfer can be resumed after the quota resets."""


class YouTubeBackend(ABC):
    name = "base"
    supports_albums = False
    supports_artists = False
    supports_reorder = True

    @property
    @abstractmethod
    def connected(self) -> bool: ...

    @abstractmethod
    def account_label(self) -> str: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def list_playlists(self) -> list[dict]:
        """[{id, title, count}] of the user's own playlists."""

    @abstractmethod
    def create_playlist(self, title: str, description: str, privacy: str) -> str: ...

    @abstractmethod
    def playlist_items(self, playlist_id: str) -> list[dict]:
        """Ordered [{video_id, item_id}] - item_id is the backend handle used for moves."""

    @abstractmethod
    def add_to_playlist(self, playlist_id: str, video_ids: list[str]) -> None:
        """Appends in the given order."""

    @abstractmethod
    def move_item(self, playlist_id: str, item: dict, new_index: int, current: list[dict]) -> None:
        """Move `item` so it ends up at `new_index` of `current` (list is NOT modified here)."""

    @abstractmethod
    def liked_video_ids(self) -> set[str]: ...

    @abstractmethod
    def like(self, video_id: str) -> None: ...

    def save_album(self, title: str, artists: list[str], searcher, year: str = "") -> str | None:
        return None

    def follow_artist(self, name: str, searcher) -> str | None:
        return None

    def quota_info(self) -> str:
        return ""
