"""Utility functions that translate Lidarr API payloads into DTOs."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from models import (
    AddAlbumOptions,
    AlbumAddType,
    AlbumRelease,
    AlbumResourceDTO,
    AlbumStatistics,
    ArtistResourceDTO,
    ArtistStatistics,
    ArtistStatusType,
    Link,
    MediaCover,
    MediaCoverType,
    MediumSummary,
    NewItemMonitorType,
    Ratings,
)


def _parse_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def _enum_or_none(enum_cls, value):
    if value is None:
        return None
    try:
        return enum_cls(value)
    except ValueError:
        return None


def _tuple_or_none(items: Optional[Iterable[Any]]) -> Optional[Tuple[Any, ...]]:
    if not items:
        return None
    if isinstance(items, (str, bytes)):
        return None
    try:
        return tuple(items)
    except TypeError:
        return None


def _coerce_mapping(payload: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    if isinstance(payload, Mapping):
        return dict(payload)
    return {}


def _parse_ratings(value: Optional[Dict[str, Any]]) -> Optional[Ratings]:
    if not isinstance(value, Mapping):
        return None
    return Ratings(votes=value.get("votes"), value=value.get("value"))


def _parse_album_statistics(value: Optional[Dict[str, Any]]) -> Optional[AlbumStatistics]:
    if not isinstance(value, Mapping):
        return None
    return AlbumStatistics(
        track_file_count=value.get("trackFileCount"),
        track_count=value.get("trackCount"),
        total_track_count=value.get("totalTrackCount"),
        size_on_disk=value.get("sizeOnDisk"),
        percent_of_tracks=value.get("percentOfTracks"),
    )


def _parse_artist_statistics(value: Optional[Dict[str, Any]]) -> Optional[ArtistStatistics]:
    if not isinstance(value, Mapping):
        return None
    return ArtistStatistics(
        album_count=value.get("albumCount"),
        track_file_count=value.get("trackFileCount"),
        track_count=value.get("trackCount"),
        total_track_count=value.get("totalTrackCount"),
        size_on_disk=value.get("sizeOnDisk"),
        percent_of_tracks=value.get("percentOfTracks"),
    )


def _parse_links(items: Optional[Sequence[Dict[str, Any]]]) -> Optional[Tuple[Link, ...]]:
    if not items or isinstance(items, (str, bytes)):
        return None
    links = []
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        links.append(Link(url=entry.get("url"), name=entry.get("name")))
    return tuple(links) if links else None


def _parse_media_covers(items: Optional[Sequence[Dict[str, Any]]]) -> Optional[Tuple[MediaCover, ...]]:
    if not items or isinstance(items, (str, bytes)):
        return None
    covers = []
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        cover_type = _enum_or_none(MediaCoverType, entry.get("coverType"))
        covers.append(
            MediaCover(
                url=entry.get("url"),
                remote_url=entry.get("remoteUrl"),
                cover_type=cover_type or MediaCoverType.UNKNOWN,
                extension=entry.get("extension"),
            )
        )
    return tuple(covers) if covers else None


def _parse_mediums(items: Optional[Sequence[Dict[str, Any]]]) -> Optional[Tuple[MediumSummary, ...]]:
    if not items or isinstance(items, (str, bytes)):
        return None
    mediums = []
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        mediums.append(
            MediumSummary(
                medium_number=entry.get("mediumNumber"),
                medium_name=entry.get("mediumName"),
                medium_format=entry.get("mediumFormat"),
            )
        )
    return tuple(mediums) if mediums else None


def _parse_album_releases(items: Optional[Sequence[Dict[str, Any]]]) -> Optional[Tuple[AlbumRelease, ...]]:
    if not items or isinstance(items, (str, bytes)):
        return None
    releases = []
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        releases.append(
            AlbumRelease(
                id=entry.get("id"),
                title=entry.get("title"),
                foreign_release_id=entry.get("foreignReleaseId"),
                status=entry.get("status"),
                duration=entry.get("duration"),
                track_count=entry.get("trackCount"),
                medium_count=entry.get("mediumCount"),
                disambiguation=entry.get("disambiguation"),
                country=_tuple_or_none(entry.get("country")),
            )
        )
    return tuple(releases) if releases else None


def _parse_add_album_options(value: Optional[Dict[str, Any]]) -> Optional[AddAlbumOptions]:
    if not isinstance(value, Mapping):
        return None
    add_type = _enum_or_none(AlbumAddType, value.get("addType"))
    if not add_type:
        return None
    return AddAlbumOptions(add_type=add_type, search_for_new_album=bool(value.get("searchForNewAlbum")))


def parse_album_resource(payload: Dict[str, Any]) -> AlbumResourceDTO:
    data = _coerce_mapping(payload)
    return AlbumResourceDTO(
        id=data.get("id"),
        title=data.get("title"),
        disambiguation=data.get("disambiguation"),
        overview=data.get("overview"),
        artist_id=data.get("artistId"),
        foreign_album_id=data.get("foreignAlbumId"),
        release_date=_parse_datetime(data.get("releaseDate")),
        album_type=data.get("albumType"),
        secondary_types=_tuple_or_none(data.get("secondaryTypes")),
        duration=data.get("duration"),
        monitored=bool(data.get("monitored")),
        any_release_ok=bool(data.get("anyReleaseOk")),
        profile_id=data.get("profileId"),
        genres=_tuple_or_none(data.get("genres")),
        releases=_parse_album_releases(data.get("releases")),
        media=_parse_mediums(data.get("media")),
        images=_parse_media_covers(data.get("images")),
        links=_parse_links(data.get("links")),
        statistics=_parse_album_statistics(data.get("statistics")),
        add_options=_parse_add_album_options(data.get("addOptions")),
        remote_cover=data.get("remoteCover"),
    )


def parse_artist_resource(payload: Dict[str, Any]) -> ArtistResourceDTO:
    data = _coerce_mapping(payload)
    return ArtistResourceDTO(
        id=data.get("id"),
        status=_enum_or_none(ArtistStatusType, data.get("status")),
        artist_name=data.get("artistName"),
        artist_type=data.get("artistType"),
        disambiguation=data.get("disambiguation"),
        overview=data.get("overview"),
        foreign_artist_id=data.get("foreignArtistId"),
        mb_id=data.get("mbId"),
        tadb_id=data.get("tadbId"),
        discogs_id=data.get("discogsId"),
        remote_poster=data.get("remotePoster"),
        path=data.get("path"),
        quality_profile_id=data.get("qualityProfileId"),
        metadata_profile_id=data.get("metadataProfileId"),
        monitored=bool(data.get("monitored")),
        monitor_new_items=_enum_or_none(NewItemMonitorType, data.get("monitorNewItems")),
        root_folder_path=data.get("rootFolderPath"),
        genres=_tuple_or_none(data.get("genres")),
        images=_parse_media_covers(data.get("images")),
        links=_parse_links(data.get("links")),
        ratings=_parse_ratings(data.get("ratings")),
        statistics=_parse_artist_statistics(data.get("statistics")),
    )
