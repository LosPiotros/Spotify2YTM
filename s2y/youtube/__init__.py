from .base import QuotaExceeded, YouTubeBackend, YouTubeError


def make_backend(kind: str, db) -> YouTubeBackend:
    if kind == "dataapi":
        from .data_api_backend import DataApiBackend

        return DataApiBackend(db)
    from .ytm_backend import YTMusicBackend

    return YTMusicBackend()


__all__ = ["make_backend", "YouTubeBackend", "YouTubeError", "QuotaExceeded"]
