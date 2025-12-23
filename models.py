"""Domain DTOs that mirror the Lidarr OpenAPI schema segments in vorgabe.json.

Only the properties required by the stateless UI (artist discovery, album
surfacing, and album requests) are represented here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple


class AlbumAddType(str, Enum):
    """maps AlbumAddType"""

    AUTOMATIC = "automatic"
    MANUAL = "manual"


class ArtistStatusType(str, Enum):
    """maps ArtistStatusType"""

    CONTINUING = "continuing"
    ENDED = "ended"
    DELETED = "deleted"


class MediaCoverType(str, Enum):
    """maps MediaCoverTypes"""

    UNKNOWN = "unknown"
    POSTER = "poster"
    BANNER = "banner"
    FANART = "fanart"
    SCREENSHOT = "screenshot"
    HEADSHOT = "headshot"
    COVER = "cover"
    DISC = "disc"
    LOGO = "logo"
    CLEARLOGO = "clearlogo"


class NewItemMonitorType(str, Enum):
    """maps NewItemMonitorTypes"""

    ALL = "all"
    NONE = "none"
    NEW = "new"


@dataclass(frozen=True)
class Link:
    """maps Links"""

    url: Optional[str]
    name: Optional[str]


@dataclass(frozen=True)
class MediaCover:
    """maps MediaCover"""

    url: Optional[str]
    remote_url: Optional[str]
    cover_type: MediaCoverType
    extension: Optional[str]


@dataclass(frozen=True)
class Ratings:
    """maps Ratings"""

    votes: Optional[int]
    value: Optional[float]


@dataclass(frozen=True)
class AlbumStatistics:
    """maps AlbumStatisticsResource"""

    track_file_count: Optional[int]
    track_count: Optional[int]
    total_track_count: Optional[int]
    size_on_disk: Optional[int]
    percent_of_tracks: Optional[float]


@dataclass(frozen=True)
class ArtistStatistics:
    """maps ArtistStatisticsResource"""

    album_count: Optional[int]
    track_file_count: Optional[int]
    track_count: Optional[int]
    total_track_count: Optional[int]
    size_on_disk: Optional[int]
    percent_of_tracks: Optional[float]


@dataclass(frozen=True)
class MediumSummary:
    """maps MediumResource (limited to descriptive fields used in UI)."""

    medium_number: Optional[int]
    medium_name: Optional[str]
    medium_format: Optional[str]


@dataclass(frozen=True)
class AlbumRelease:
    """maps AlbumReleaseResource (UI needs ids, naming, and counts)."""

    id: int
    title: Optional[str]
    foreign_release_id: Optional[str]
    status: Optional[str]
    duration: Optional[int]
    track_count: Optional[int]
    medium_count: Optional[int]
    disambiguation: Optional[str]
    country: Optional[Tuple[str, ...]]


@dataclass(frozen=True)
class AddAlbumOptions:
    """maps AddAlbumOptions"""

    add_type: AlbumAddType
    search_for_new_album: bool


@dataclass(frozen=True)
class AlbumResourceDTO:
    """Minimal view of AlbumResource for listings and requests."""

    id: int
    title: Optional[str]
    disambiguation: Optional[str]
    overview: Optional[str]
    artist_id: int
    foreign_album_id: Optional[str]
    release_date: Optional[datetime]
    album_type: Optional[str]
    secondary_types: Optional[Tuple[str, ...]]
    duration: Optional[int]
    monitored: bool
    any_release_ok: bool
    profile_id: int
    genres: Optional[Tuple[str, ...]]
    releases: Optional[Tuple[AlbumRelease, ...]]
    media: Optional[Tuple[MediumSummary, ...]]
    images: Optional[Tuple[MediaCover, ...]]
    links: Optional[Tuple[Link, ...]]
    statistics: Optional[AlbumStatistics]
    add_options: Optional[AddAlbumOptions]
    remote_cover: Optional[str]


@dataclass(frozen=True)
class ArtistResourceDTO:
    """Minimal view of ArtistResource for search results and defaults."""

    id: int
    status: Optional[ArtistStatusType]
    artist_name: Optional[str]
    artist_type: Optional[str]
    disambiguation: Optional[str]
    overview: Optional[str]
    foreign_artist_id: Optional[str]
    mb_id: Optional[str]
    tadb_id: Optional[int]
    discogs_id: Optional[int]
    remote_poster: Optional[str]
    path: Optional[str]
    quality_profile_id: int
    metadata_profile_id: int
    monitored: bool
    monitor_new_items: Optional[NewItemMonitorType]
    root_folder_path: Optional[str]
    genres: Optional[Tuple[str, ...]]
    images: Optional[Tuple[MediaCover, ...]]
    links: Optional[Tuple[Link, ...]]
    ratings: Optional[Ratings]
    statistics: Optional[ArtistStatistics]


@dataclass(frozen=True)
class TrackResourceDTO:
    """Subset of TrackResource used to surface per-track availability."""

    id: int
    artist_id: int
    album_id: int
    foreign_track_id: Optional[str]
    foreign_recording_id: Optional[str]
    track_file_id: Optional[int]
    track_number: Optional[str]
    absolute_track_number: Optional[int]
    title: Optional[str]
    duration: Optional[int]
    explicit: bool
    medium_number: Optional[int]
    has_file: bool
    ratings: Optional[Ratings]
