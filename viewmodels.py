"""View models and availability logic for server-rendered album UI."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional

from models import AlbumResourceDTO, ArtistResourceDTO


class AlbumAvailability(str, Enum):
    AVAILABLE = "available"
    MISSING = "missing"
    REQUESTED = "requested"


@dataclass(frozen=True)
class AlbumViewModel:
    id: int
    title: Optional[str]
    year: Optional[int]
    status: AlbumAvailability


def album_to_view_model(album: AlbumResourceDTO) -> AlbumViewModel:
    """Collapse an AlbumResource into the simplified Overseerr-like status."""

    year = album.release_date.year if album.release_date else None

    has_track_files = bool(
        album.statistics and album.statistics.track_file_count and album.statistics.track_file_count > 0
    )

    monitored = bool(album.monitored)

    if has_track_files:
        status = AlbumAvailability.AVAILABLE
    elif monitored:
        status = AlbumAvailability.REQUESTED
    else:
        status = AlbumAvailability.MISSING

    return AlbumViewModel(id=album.id, title=album.title, year=year, status=status)


@dataclass(frozen=True)
class ArtistLibraryEntry:
    id: int
    name: Optional[str]
    monitored: bool
    album_count: int


def artist_to_library_entry(artist: ArtistResourceDTO) -> ArtistLibraryEntry:
    album_count = 0
    if artist.statistics and artist.statistics.album_count is not None:
        album_count = artist.statistics.album_count
    return ArtistLibraryEntry(
        id=artist.id,
        name=artist.artist_name,
        monitored=bool(artist.monitored),
        album_count=album_count,
    )


@dataclass(frozen=True)
class ArtistAlbumGroup:
    artist_id: Optional[int]
    artist_name: Optional[str]
    albums: List[AlbumViewModel]


@dataclass(frozen=True)
class SearchResultState(str, Enum):
    UNKNOWN = "unknown"
    ADDED = "added"
    NOT_ADDED = "not-added"
    PARTIAL = "partial"


@dataclass(frozen=True)
class SearchResultViewModel:
    type: str
    mbid: str
    title: str
    artist: Optional[str]
    secondary_info: Optional[str] = None
    score: Optional[int] = None
    artist_mbid: Optional[str] = None
    state: SearchResultState = SearchResultState.UNKNOWN


def search_result_from_musicbrainz(
    *,
    entity_type: str,
    mbid: Optional[str],
    title: Optional[str],
    artist_credit: Optional[str],
    disambiguation: Optional[str] = None,
    year: Optional[str] = None,
    country: Optional[str] = None,
    score: Optional[int] = None,
    artist_mbid: Optional[str] = None,
) -> SearchResultViewModel:
    normalized_type = _normalize_entity_type(entity_type)
    secondary_parts = [part for part in (year, country, disambiguation) if part]
    secondary_info = " · ".join(secondary_parts) if secondary_parts else None
    return SearchResultViewModel(
        type=normalized_type,
        mbid=mbid or "",
        title=title or "Unknown",
        artist=artist_credit,
        secondary_info=secondary_info,
        score=score if isinstance(score, int) else None,
        artist_mbid=artist_mbid,
    )


def _normalize_entity_type(value: Optional[str]) -> str:
    mapping = {
        "artist": "artist",
        "album": "album",
        "release": "album",
        "release-group": "album",
        "recording": "song",
        "track": "song",
    }
    if not value:
        return "song"
    return mapping.get(value.lower(), "song")


@dataclass(frozen=True)
class DownloadViewModel:
    title: str
    artist: Optional[str]
    album: Optional[str]
    progress: Optional[int]
    status: str
    time: Optional[str]
    source: str


def download_from_queue(entry: Mapping[str, Any]) -> DownloadViewModel:
    data = _coerce_mapping(entry)
    artist_name = _extract_artist_name(data.get("artist"))
    album_title = _extract_album_title(data.get("album"))
    title = _first_non_empty(data.get("title"), album_title, "Unknown release")
    progress = _queue_progress(data.get("size"), data.get("sizeleft"))
    status = _queue_status(data, progress)
    timestamp = _parse_datetime_safe(data.get("estimatedCompletionTime")) or _parse_datetime_safe(data.get("added"))

    return DownloadViewModel(
        title=title,
        artist=artist_name,
        album=album_title,
        progress=progress,
        status=status,
        time=_format_relative_time(timestamp),
        source="queue",
    )


def download_from_history(entry: Mapping[str, Any]) -> DownloadViewModel:
    data = _coerce_mapping(entry)
    artist_name = _extract_artist_name(data.get("artist"))
    album_title = _extract_album_title(data.get("album"))
    title = _first_non_empty(data.get("sourceTitle"), album_title, "Unknown release")
    status = _history_status(str(data.get("eventType") or ""))
    timestamp = _parse_datetime_safe(data.get("date"))
    progress = 100 if status == "completed" else (0 if status == "failed" else None)

    return DownloadViewModel(
        title=title,
        artist=artist_name,
        album=album_title,
        progress=progress,
        status=status,
        time=_format_relative_time(timestamp),
        source="history",
    )


def _coerce_mapping(value: Optional[object]) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _extract_artist_name(value: Optional[object]) -> Optional[str]:
    artist = _coerce_mapping(value)
    return artist.get("artistName") or artist.get("name") or artist.get("title")


def _extract_album_title(value: Optional[object]) -> Optional[str]:
    album = _coerce_mapping(value)
    return album.get("title")


def _first_non_empty(*candidates: Optional[str]) -> str:
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return "Unknown release"


def _queue_progress(size: Optional[Any], size_left: Optional[Any]) -> Optional[int]:
    try:
        total = float(size)
        remaining = float(size_left)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return None
    completed = max(0.0, min(total, total - remaining))
    percent = int(max(0.0, min(100.0, round((completed / total) * 100))))
    return percent


def _queue_status(data: Mapping[str, Any], progress: Optional[int]) -> str:
    status_blob = " ".join(
        str(data.get(key) or "") for key in ("status", "trackedDownloadStatus", "trackedDownloadState")
    ).lower()
    if "fail" in status_blob or "error" in status_blob or (data.get("errorMessage") or ""):
        return "failed"
    if (progress is not None and progress >= 100) or "complete" in status_blob:
        return "completed"
    return "downloading"


def _history_status(event_type: str) -> str:
    normalized = event_type.lower()
    if normalized in {"downloadfailed"}:
        return "failed"
    if normalized in {"downloadimported", "trackfileimported", "artistfolderimported"}:
        return "completed"
    return "downloading"


def _parse_datetime_safe(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        timestamp = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _format_relative_time(value: Optional[datetime]) -> Optional[str]:
    if not value:
        return None
    now = datetime.now(timezone.utc)
    delta_seconds = int((value - now).total_seconds())
    label = _describe_duration(abs(delta_seconds))
    if not label:
        return None
    if delta_seconds >= 0:
        return f"in {label}"
    return f"{label} ago"


def _describe_duration(seconds: int) -> Optional[str]:
    if seconds < 0:
        return None
    units = (
        (3600 * 24, "day"),
        (3600, "hour"),
        (60, "minute"),
        (1, "second"),
    )
    for unit_seconds, label in units:
        if seconds >= unit_seconds:
            value = seconds // unit_seconds
            suffix = "s" if value != 1 else ""
            return f"{value} {label}{suffix}"
    return None
