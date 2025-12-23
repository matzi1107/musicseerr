"""Flask application delivering the HTMX-friendly artist search flow."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from flask import Flask, render_template, request

from config import APP_CONFIG
from lidarr_client import (
    LidarrClient,
    LidarrClientConfig,
    LidarrClientError,
)
from musicbrainz_client import MusicBrainzClient, MusicBrainzClientError
from mappers import parse_album_resource, parse_artist_resource
from viewmodels import (
    AlbumViewModel,
    ArtistAlbumGroup,
    ArtistLibraryEntry,
    DownloadViewModel,
    SearchResultState,
    SearchResultViewModel,
    album_to_view_model,
    artist_to_library_entry,
    download_from_history,
    download_from_queue,
    search_result_from_musicbrainz,
)

app = Flask(__name__)

FRIENDLY_LIDARR_ERROR = "We can't reach Lidarr right now. Please try again shortly."
FRIENDLY_CONFIG_ERROR = "Our server configuration needs attention. Please contact an administrator."
ARTIST_NOT_FOUND_MESSAGE = "We couldn't find that artist. Try another search."
REQUEST_MISSING_ARTIST_MESSAGE = "We couldn't process that request. Reload the artist and try again."
FRIENDLY_MUSICBRAINZ_ERROR = "MusicBrainz search is unavailable. Please try again soon."
MUSICBRAINZ_SEARCH_LIMIT = 6
MUSICBRAINZ_TIMEOUT_NOTICE = "MusicBrainz took too long to return all matches. Showing everything we did receive."
MUSICBRAINZ_PARTIAL_NOTICE = "MusicBrainz couldn't return {kind} matches right now. We'll show the rest while it catches up."
LIDARR_STATE_WARNING = "Couldn't reach Lidarr to verify library status, so results may appear as untracked."
LIDARR_MISSING_MBID_MESSAGE = "Lidarr hasn't indexed this MusicBrainz entry yet. Add it to Lidarr or try again after it refreshes."
LIDARR_LOOKUP_MISMATCH_MESSAGE = "Lidarr responded with a different entry than requested. Refresh Lidarr's metadata and try again."
ALBUM_NOT_SYNCED_MESSAGE = "Lidarr hasn't matched that album MBID yet. Add the artist or wait for Lidarr to finish syncing, then retry."
SONG_PARENT_NOT_FOUND_MESSAGE = "We couldn't locate the parent album for that song yet. Try again later once Lidarr refreshes."


class SearchActionError(RuntimeError):
    """Raised when a MusicBrainz selection cannot be fulfilled in Lidarr."""


def _as_mapping(value: Optional[object]) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _as_dict_list(value: Optional[object]) -> List[Dict[str, Any]]:
    iterable: Optional[Sequence[Any]] = None
    if isinstance(value, Mapping):
        candidate = value.get("records")
        if isinstance(candidate, Sequence) and not isinstance(candidate, (str, bytes)):
            iterable = candidate
        elif "records" not in value:
            return [dict(value)]
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        iterable = value
    if iterable is None:
        return []
    records: List[Dict[str, Any]] = []
    for entry in iterable:
        if isinstance(entry, Mapping):
            records.append(dict(entry))
    return records


def _search_musicbrainz_results(term: str) -> Tuple[List[SearchResultViewModel], List[str]]:
    if not term:
        return [], []

    results: List[SearchResultViewModel] = []
    notices: List[str] = []

    with MusicBrainzClient() as client:
        search_plan = (
            ("artist", client.search_artists),
            ("album", client.search_release_groups),
            ("song", client.search_recordings),
        )
        for label, search_fn in search_plan:
            try:
                matches = search_fn(term, limit=MUSICBRAINZ_SEARCH_LIMIT)
            except MusicBrainzClientError as exc:
                notices.append(_musicbrainz_partial_notice(label, exc))
                continue

            for match in matches:
                results.append(
                    search_result_from_musicbrainz(
                        entity_type=match.entity_type,
                        mbid=match.mbid,
                        title=match.name,
                        artist_credit=match.artist_credit,
                        disambiguation=match.disambiguation,
                        score=match.score,
                        artist_mbid=match.primary_artist_mbid,
                    )
                )

    return results, notices


def _musicbrainz_partial_notice(kind: str, error: Exception) -> str:
    description = str(error).lower()
    if "timeout" in description:
        return MUSICBRAINZ_TIMEOUT_NOTICE
    friendly_kind = kind.capitalize()
    return MUSICBRAINZ_PARTIAL_NOTICE.format(kind=friendly_kind)


def _annotate_results_with_lidarr_state(
    results: List[SearchResultViewModel],
) -> Tuple[List[SearchResultViewModel], Optional[str]]:
    if not results:
        return results, None

    try:
        with LidarrClient(_build_client_config()) as client:
            artist_cache: Dict[str, SearchResultState] = {}
            album_cache: Dict[str, SearchResultState] = {}
            recording_cache: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
            annotated: List[SearchResultViewModel] = []
            for result in results:
                state = _determine_result_state(
                    client,
                    result,
                    artist_cache=artist_cache,
                    album_cache=album_cache,
                    recording_cache=recording_cache,
                )
                annotated.append(replace(result, state=state))
    except (LidarrClientError, RuntimeError):
        return results, LIDARR_STATE_WARNING
    return annotated, None


def _determine_result_state(
    client: LidarrClient,
    result: SearchResultViewModel,
    *,
    artist_cache: Dict[str, SearchResultState],
    album_cache: Dict[str, SearchResultState],
    recording_cache: Dict[str, Tuple[Optional[str], Optional[str]]],
) -> SearchResultState:
    result_type = (result.type or "").lower()
    if result_type == "artist":
        return _artist_state_from_lidarr(client, result.mbid, artist_cache)
    if result_type == "album":
        return _album_state_from_lidarr(
            client,
            result.mbid,
            result.artist_mbid,
            artist_cache,
            album_cache,
        )
    if result_type == "song":
        return _song_state_from_lidarr(
            client,
            result.mbid,
            artist_cache,
            album_cache,
            recording_cache,
        )
    return SearchResultState.UNKNOWN


def _artist_state_from_lidarr(
    client: LidarrClient,
    mbid: Optional[str],
    cache: Dict[str, SearchResultState],
) -> SearchResultState:
    normalized = _normalize_mbid(mbid)
    if not normalized:
        return SearchResultState.UNKNOWN
    if normalized in cache:
        return cache[normalized]

    payload = client.get_artists(mb_id=normalized)
    entries = _as_dict_list(payload)
    if entries:
        state = _artist_state_from_library_entry(entries[0])
    else:
        state = SearchResultState.NOT_ADDED
    cache[normalized] = state
    return state


def _album_state_from_lidarr(
    client: LidarrClient,
    release_group_mbid: Optional[str],
    artist_mbid: Optional[str],
    artist_cache: Dict[str, SearchResultState],
    album_cache: Dict[str, SearchResultState],
) -> SearchResultState:
    normalized = _normalize_mbid(release_group_mbid)
    if not normalized:
        return SearchResultState.UNKNOWN
    if normalized in album_cache:
        return album_cache[normalized]

    term = _lookup_term_for_mbid(normalized)
    if not term:
        album_cache[normalized] = SearchResultState.UNKNOWN
        return SearchResultState.UNKNOWN

    payload = client.album_lookup(term)
    entries = _as_dict_list(payload)
    for entry in entries:
        entry_mbid = _normalize_mbid(
            entry.get("foreignAlbumId")
            or entry.get("releaseGroupId")
            or entry.get("mbId")
        )
        if entry_mbid != normalized:
            continue
        artist_entry = _as_mapping(entry.get("artist"))
        artist_entry_mbid = _normalize_mbid(artist_entry.get("mbId") or artist_entry.get("foreignArtistId"))
        if artist_entry_mbid:
            artist_cache[artist_entry_mbid] = SearchResultState.ADDED
        album_cache[normalized] = SearchResultState.ADDED
        return SearchResultState.ADDED

    if artist_mbid:
        artist_state = _artist_state_from_lidarr(client, artist_mbid, artist_cache)
        if artist_state == SearchResultState.ADDED:
            album_cache[normalized] = SearchResultState.PARTIAL
            return SearchResultState.PARTIAL

    album_cache[normalized] = SearchResultState.NOT_ADDED
    return SearchResultState.NOT_ADDED


def _song_state_from_lidarr(
    client: LidarrClient,
    recording_mbid: Optional[str],
    artist_cache: Dict[str, SearchResultState],
    album_cache: Dict[str, SearchResultState],
    recording_cache: Dict[str, Tuple[Optional[str], Optional[str]]],
) -> SearchResultState:
    normalized = _normalize_mbid(recording_mbid)
    if not normalized:
        return SearchResultState.UNKNOWN
    release_group_mbid: Optional[str]
    artist_mbid: Optional[str]
    if normalized in recording_cache:
        release_group_mbid, artist_mbid = recording_cache[normalized]
    else:
        try:
            release_group_mbid, artist_mbid = _resolve_release_group_from_recording(normalized)
        except MusicBrainzClientError:
            recording_cache[normalized] = (None, None)
            return SearchResultState.UNKNOWN
        recording_cache[normalized] = (release_group_mbid, artist_mbid)

    if not release_group_mbid:
        return SearchResultState.UNKNOWN

    return _album_state_from_lidarr(
        client,
        release_group_mbid,
        artist_mbid,
        artist_cache,
        album_cache,
    )


def _artist_state_from_library_entry(entry: Mapping[str, Any]) -> SearchResultState:
    coverage = _artist_library_coverage(entry)
    if coverage is None:
        return SearchResultState.ADDED
    if coverage >= 0.98:
        return SearchResultState.ADDED
    return SearchResultState.PARTIAL


def _artist_library_coverage(entry: Mapping[str, Any]) -> Optional[float]:
    statistics = _as_mapping(entry.get("statistics"))
    percent_value = _safe_float(statistics.get("percentOfTracks"))
    if percent_value is not None:
        normalized_percent = percent_value / 100.0 if percent_value > 1 else percent_value
        return max(0.0, min(1.0, normalized_percent))

    available_tracks = _safe_int(statistics.get("trackFileCount"))
    total_tracks = _safe_int(statistics.get("totalTrackCount") or statistics.get("trackCount"))
    if total_tracks and total_tracks > 0 and available_tracks is not None:
        coverage = available_tracks / max(1, total_tracks)
        return max(0.0, min(1.0, coverage))

    if available_tracks is not None:
        return 0.0 if available_tracks == 0 else 0.5

    return None


def _safe_int(value: Optional[object]) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_float(value: Optional[object]) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _search_result_sort_key(value: SearchResultViewModel) -> Tuple[int, str]:
    score = value.score if isinstance(value.score, int) else -1
    return (score, (value.title or ""))


def _normalize_mbid(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    return normalized or None


def _lookup_term_for_mbid(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = str(value).strip()
    if not trimmed:
        return None
    return f"mbid:{trimmed}"


def _primary_artist_mbid_from_credit(value: Optional[object]) -> Optional[str]:
    if not isinstance(value, list):
        return None
    for chunk in value:
        if not isinstance(chunk, Mapping):
            continue
        artist = chunk.get("artist")
        if isinstance(artist, Mapping):
            mbid = artist.get("id")
            if mbid:
                return str(mbid)
    return None


def _fetch_artist_default_settings(client: LidarrClient) -> Optional[Dict[str, Any]]:
    payload = client.get_artists()
    entries = _as_dict_list(payload)
    for entry in entries:
        quality_profile_id = entry.get("qualityProfileId")
        metadata_profile_id = entry.get("metadataProfileId")
        root_folder_path = entry.get("rootFolderPath")
        if not (quality_profile_id and metadata_profile_id and root_folder_path):
            continue
        return {
            "qualityProfileId": quality_profile_id,
            "metadataProfileId": metadata_profile_id,
            "rootFolderPath": root_folder_path,
            "monitorNewItems": entry.get("monitorNewItems"),
            "monitored": True,
            "tags": entry.get("tags") or [],
        }
    return None


def _build_artist_add_payload(
    lookup_entry: Mapping[str, Any],
    defaults: Mapping[str, Any],
) -> Dict[str, Any]:
    data = _as_mapping(lookup_entry)
    artist_name = data.get("artistName") or data.get("artist") or data.get("name")
    foreign_artist_id = data.get("mbId") or data.get("foreignArtistId")
    if not artist_name or not foreign_artist_id:
        raise SearchActionError("MusicBrainz artist could not be resolved in Lidarr.")

    monitor_new_items = defaults.get("monitorNewItems") or "all"

    payload = {
        "artistName": artist_name,
        "foreignArtistId": foreign_artist_id,
        "qualityProfileId": defaults["qualityProfileId"],
        "metadataProfileId": defaults["metadataProfileId"],
        "rootFolderPath": defaults["rootFolderPath"],
        "monitor": "all",
        "monitored": True,
        "monitorNewItems": monitor_new_items,
        "tags": defaults.get("tags") or [],
        "addOptions": {
            "monitor": "all",
            "monitored": True,
            "searchForMissingAlbums": True,
        },
    }
    return payload


def _ensure_artist_present(client: LidarrClient, mbid: Optional[str]) -> Tuple[Optional[int], bool]:
    normalized = _normalize_mbid(mbid)
    if not normalized:
        return None, False

    payload = client.get_artists(mb_id=normalized)
    entries = _as_dict_list(payload)
    if entries:
        artist_id = _safe_int(entries[0].get("id"))
        return artist_id, False

    term = _lookup_term_for_mbid(normalized)
    if not term:
        return None, False

    lookup_entries = _as_dict_list(client.artist_lookup(term))
    target_entry: Optional[Dict[str, Any]] = None
    for entry in lookup_entries:
        entry_mbid = _normalize_mbid(entry.get("mbId") or entry.get("foreignArtistId"))
        if entry_mbid == normalized:
            target_entry = dict(entry)
            break
    if not target_entry:
        raise SearchActionError("MusicBrainz artist could not be resolved in Lidarr.")

    defaults = _fetch_artist_default_settings(client)
    if not defaults:
        raise SearchActionError("Add one artist inside Lidarr first to establish default folders and profiles.")

    add_payload = _build_artist_add_payload(target_entry, defaults)

    response = client.add_artist(add_payload)
    response_map = _as_mapping(response)
    artist_id = _safe_int(response_map.get("id"))
    return artist_id, True


def _mark_album_monitored(client: LidarrClient, album_id: Optional[int]) -> bool:
    if not album_id:
        return False
    payload = client.get_album(album_id)
    payload_map = _as_mapping(payload)
    if not payload_map:
        return False
    payload_map["monitored"] = True
    add_options = _as_mapping(payload_map.get("addOptions"))
    add_options.setdefault("searchForNewAlbum", True)
    add_options.setdefault("addType", add_options.get("addType") or "automatic")
    payload_map["addOptions"] = add_options
    client.add_album(payload_map)
    return True


def _ensure_album_requested(
    client: LidarrClient,
    release_group_mbid: Optional[str],
    artist_mbid: Optional[str],
) -> bool:
    normalized = _normalize_mbid(release_group_mbid)
    if not normalized:
        return False

    artist_lookup_mbid = artist_mbid or _lookup_release_group_artist_mbid(normalized)
    artist_id: Optional[int] = None
    if artist_lookup_mbid:
        artist_id, _ = _ensure_artist_present(client, artist_lookup_mbid)

    album_id, album_artist_id = _resolve_album_resolution(client, normalized)
    if not artist_id:
        artist_id = album_artist_id

    if not album_id and not artist_id and artist_lookup_mbid:
        artist_id, _ = _ensure_artist_present(client, artist_lookup_mbid)
        album_id, album_artist_id = _resolve_album_resolution(client, normalized)
        if not artist_id:
            artist_id = album_artist_id

    if not album_id and artist_id:
        albums_payload = client.get_albums_by_artist(artist_id, include_all_artist_albums=True)
        for entry in _as_dict_list(albums_payload):
            entry_mbid = _normalize_mbid(entry.get("foreignAlbumId") or entry.get("releaseGroupId"))
            if entry_mbid == normalized:
                album_id = _safe_int(entry.get("id"))
                break

    if not album_id:
        return False

    return _mark_album_monitored(client, album_id)


def _ensure_song_album_requested(client: LidarrClient, recording_mbid: Optional[str]) -> bool:
    normalized = _normalize_mbid(recording_mbid)
    if not normalized:
        return False

    release_group_mbid, artist_mbid = _resolve_release_group_from_recording(normalized)
    if not release_group_mbid:
        return False
    return _ensure_album_requested(client, release_group_mbid, artist_mbid)


def _resolve_artist_id_from_lidarr_lookup(client: LidarrClient, mbid: str) -> Optional[int]:
    term = _lookup_term_for_mbid(mbid)
    target = _normalize_mbid(mbid)
    if not term or not target:
        return None

    payload = client.artist_lookup(term)
    entries = _as_dict_list(payload)
    for entry in entries:
        entry_mbid = _normalize_mbid(entry.get("mbId") or entry.get("foreignArtistId"))
        if entry_mbid != target:
            continue
        artist_id = _safe_int(entry.get("id"))
        if artist_id:
            return artist_id
    return None


def _resolve_album_resolution(client: LidarrClient, release_group_mbid: str) -> Tuple[Optional[int], Optional[int]]:
    term = _lookup_term_for_mbid(release_group_mbid)
    target = _normalize_mbid(release_group_mbid)
    if not term or not target:
        return None, None

    payload = client.album_lookup(term)
    entries = _as_dict_list(payload)
    for entry in entries:
        album_mbid = _normalize_mbid(entry.get("foreignAlbumId") or entry.get("releaseGroupId"))
        if album_mbid != target:
            continue
        album_id = _safe_int(entry.get("id"))
        artist_id = _safe_int(entry.get("artistId"))
        if not artist_id:
            artist = _as_mapping(entry.get("artist"))
            artist_id = _safe_int(artist.get("id"))
        if album_id or artist_id:
            return album_id, artist_id
    return None, None


def _resolve_release_group_from_recording(recording_mbid: str) -> Tuple[Optional[str], Optional[str]]:
    normalized = str(recording_mbid or "").strip()
    if not normalized:
        return None, None

    with MusicBrainzClient() as client:
        payload = client.lookup_recording(normalized, includes=["releases", "release-groups", "artists"])

    release_group = _as_mapping(payload.get("release-group") or payload.get("releaseGroup"))
    release_group_id = release_group.get("id")
    release_group_id = str(release_group_id) if release_group_id else None

    artist_mbid = _primary_artist_mbid_from_credit(release_group.get("artist-credit")) or _primary_artist_mbid_from_credit(
        payload.get("artist-credit")
    )

    releases = payload.get("releases")
    if not release_group_id and isinstance(releases, list):
        for release in releases:
            release_map = _as_mapping(release.get("release-group") or release.get("releaseGroup"))
            candidate = release_map.get("id") or release.get("release-group-id") or release.get("releaseGroupId")
            if candidate and not release_group_id:
                release_group_id = str(candidate)
            if not artist_mbid:
                artist_mbid = _primary_artist_mbid_from_credit(release_map.get("artist-credit"))
            if release_group_id and artist_mbid:
                break

    return release_group_id, artist_mbid


def _lookup_release_group_artist_mbid(release_group_mbid: str) -> Optional[str]:
    normalized = str(release_group_mbid or "").strip()
    if not normalized:
        return None

    with MusicBrainzClient() as client:
        payload = client.lookup_release_group(normalized, includes=["artists"])

    release_group = _as_mapping(payload)
    artist_mbid = _primary_artist_mbid_from_credit(release_group.get("artist-credit"))
    return artist_mbid


def _resolve_selection_artist_id(entity_type: str, mbid: str) -> int:
    normalized_type = (entity_type or "").lower()
    if normalized_type not in {"artist", "album", "song"}:
        normalized_type = "artist"

    target_mbid = mbid.strip()
    if not target_mbid:
        raise SearchActionError(REQUEST_MISSING_ARTIST_MESSAGE)

    fallback_artist_mbid: Optional[str] = None

    if normalized_type == "song":
        release_group_mbid, release_group_artist_mbid = _resolve_release_group_from_recording(target_mbid)
        if not release_group_mbid:
            raise SearchActionError(SONG_PARENT_NOT_FOUND_MESSAGE)
        normalized_type = "album"
        target_mbid = release_group_mbid
        fallback_artist_mbid = release_group_artist_mbid

    if normalized_type == "artist":
        with LidarrClient(_build_client_config()) as client:
            artist_id = _resolve_artist_id_from_lidarr_lookup(client, target_mbid)
            if artist_id:
                return artist_id
            raise SearchActionError(LIDARR_MISSING_MBID_MESSAGE)
    if normalized_type == "album":
        with LidarrClient(_build_client_config()) as client:
            _, artist_id = _resolve_album_resolution(client, target_mbid)
            if artist_id:
                return artist_id
            candidate_artist_mbid = fallback_artist_mbid or _lookup_release_group_artist_mbid(target_mbid)
            if candidate_artist_mbid:
                resolved_artist = _resolve_artist_id_from_lidarr_lookup(client, candidate_artist_mbid)
                if resolved_artist:
                    return resolved_artist
            raise SearchActionError(LIDARR_LOOKUP_MISMATCH_MESSAGE)
    raise SearchActionError(LIDARR_LOOKUP_MISMATCH_MESSAGE)


def _build_client_config() -> LidarrClientConfig:
    return LidarrClientConfig(
        base_url=APP_CONFIG.lidarr_base_url,
        api_key=APP_CONFIG.lidarr_api_key,
    )


def _render_search_response(context: dict):
    context.setdefault("notices", [])
    if request.headers.get("HX-Request"):
        return render_template("partials/search_results.html", **context)
    return render_template("search.html", **context)


def _render_artist_response(context: dict):
    if request.headers.get("HX-Request"):
        return render_template("partials/artist_detail.html", **context)
    return render_template("artist_detail.html", **context)


def _render_artist_library_response(context: dict):
    if request.headers.get("HX-Request"):
        return render_template("partials/library_artists.html", **context)
    return render_template("artists.html", **context)


def _render_album_library_response(context: dict):
    return render_template("albums.html", **context)


def _render_download_activity_response(context: dict):
    if request.headers.get("HX-Request"):
        return render_template("partials/downloads_activity.html", **context)
    return render_template("downloads.html", **context)


def _state_from_form(value: Optional[str]) -> SearchResultState:
    if not value:
        return SearchResultState.UNKNOWN
    normalized = str(value).strip().lower()
    for candidate in SearchResultState:
        if candidate.value == normalized:
            return candidate
    return SearchResultState.UNKNOWN


def _view_model_from_request_form(result_type: str, mbid: str) -> SearchResultViewModel:
    return SearchResultViewModel(
        type=result_type,
        mbid=mbid,
        title=request.form.get("title") or "Unknown",
        artist=request.form.get("artist") or None,
        secondary_info=request.form.get("secondary_info") or None,
        score=_safe_int(request.form.get("score")),
        artist_mbid=request.form.get("artist_mbid") or None,
        state=_state_from_form(request.form.get("state")),
    )


def _album_sort_key(album: AlbumViewModel):
    year = album.year or 0
    return (album.year is None, -year, (album.title or "").lower())


def _parse_datetime(value: Optional[object]) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        timestamp = value
    else:
        normalized = str(value).replace("Z", "+00:00")
        try:
            timestamp = datetime.fromisoformat(normalized)
        except ValueError:
            return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _base_artist_context() -> Dict[str, Optional[object]]:
    return {
        "artist": None,
        "albums": [],
        "album_groups": [],
        "error": None,
        "empty_state": "Select an artist to view albums.",
    }


def _group_albums_by_year(albums: List[AlbumViewModel]) -> List[Dict[str, object]]:
    if not albums:
        return []
    groups: List[Dict[str, object]] = []
    current_label: Optional[str] = None
    for album in albums:
        label = str(album.year) if album.year else "Unknown"
        if not groups or label != current_label:
            groups.append({"label": label, "albums": []})
            current_label = label
        groups[-1]["albums"].append(album)
    return groups


def _load_artist_context(artist_id: int) -> Dict[str, Optional[object]]:
    context = _base_artist_context()

    try:
        with LidarrClient(_build_client_config()) as client:
            artist_payload_raw = client.get_artist(artist_id)
            album_payload_raw = client.get_albums_by_artist(artist_id, include_all_artist_albums=True)
    except LidarrClientError:
        context["error"] = FRIENDLY_LIDARR_ERROR
        return context
    except RuntimeError:
        context["error"] = FRIENDLY_CONFIG_ERROR
        return context

    artist_payload = _as_mapping(artist_payload_raw)
    if not artist_payload:
        context["error"] = ARTIST_NOT_FOUND_MESSAGE
        return context

    artist = parse_artist_resource(artist_payload)
    album_entries = _as_dict_list(album_payload_raw)
    album_dtos = []
    for entry in album_entries:
        try:
            album_dtos.append(parse_album_resource(entry))
        except (TypeError, ValueError):
            continue
    albums = [album_to_view_model(dto) for dto in album_dtos]
    albums.sort(key=_album_sort_key)
    album_groups = _group_albums_by_year(albums)
    context.update(
        {
            "artist": artist,
            "albums": albums,
            "album_groups": album_groups,
            "empty_state": "Lidarr has no albums recorded for this artist.",
        }
    )
    return context


@app.route("/", methods=["GET"])
def home():
    context = {
        "term": "",
        "results": [],
        "error": None,
        "empty_state": "Enter an artist, album, or song to begin.",
        "notices": [],
    }
    return render_template("search.html", **context)


@app.route("/search", methods=["GET"])
def search():
    term = request.args.get("term", "").strip()
    results: List[SearchResultViewModel] = []
    error: Optional[str] = None
    empty_state: Optional[str] = "Enter an artist, album, or song to begin." if not term else None
    notices: List[str] = []

    if term:
        try:
            results, search_notices = _search_musicbrainz_results(term)
            notices.extend(search_notices)
            results, lidarr_notice = _annotate_results_with_lidarr_state(results)
            if lidarr_notice:
                notices.append(lidarr_notice)
            results.sort(key=_search_result_sort_key, reverse=True)
        except MusicBrainzClientError:
            error = FRIENDLY_MUSICBRAINZ_ERROR

        if not error and not results:
            empty_state = f"We couldn't find any results for \"{term}\". Try another idea."

    context = {
        "term": term,
        "results": results,
        "error": error,
        "empty_state": empty_state,
        "notices": notices,
    }
    return _render_search_response(context)


@app.route("/search/request/<string:entity_type>/<string:mbid>", methods=["POST"])
def request_from_search(entity_type: str, mbid: str):
    normalized_type = (entity_type or "").lower()
    if normalized_type not in {"artist", "album", "song"}:
        normalized_type = "artist"

    normalized_mbid = (mbid or "").strip()
    result_view = _view_model_from_request_form(normalized_type, normalized_mbid)
    status_message: Optional[str] = None
    error_message: Optional[str] = None
    lidarr_attempted = False

    if not normalized_mbid:
        error_message = "Missing MusicBrainz identifier."
    else:
        try:
            with LidarrClient(_build_client_config()) as client:
                if normalized_type == "artist":
                    lidarr_attempted = True
                    artist_id, created = _ensure_artist_present(client, normalized_mbid)
                    if not artist_id:
                        raise SearchActionError(LIDARR_MISSING_MBID_MESSAGE)
                    status_message = "Artist added to Lidarr" if created else "Artist already exists in Lidarr"
                elif normalized_type == "album":
                    lidarr_attempted = True
                    if not _ensure_album_requested(client, normalized_mbid, result_view.artist_mbid):
                        raise SearchActionError(ALBUM_NOT_SYNCED_MESSAGE)
                    status_message = "Album requested in Lidarr"
                else:
                    lidarr_attempted = True
                    if not _ensure_song_album_requested(client, normalized_mbid):
                        raise SearchActionError(SONG_PARENT_NOT_FOUND_MESSAGE)
                    status_message = "Album requested from this song"

                updated_state = _determine_result_state(
                    client,
                    result_view,
                    artist_cache={},
                    album_cache={},
                    recording_cache={},
                )
                result_view = replace(result_view, state=updated_state)
        except SearchActionError as exc:
            error_message = str(exc)
        except LidarrClientError:
            if lidarr_attempted and status_message is None:
                error_message = FRIENDLY_LIDARR_ERROR
        except MusicBrainzClientError:
            error_message = FRIENDLY_MUSICBRAINZ_ERROR
        except RuntimeError:
            error_message = FRIENDLY_CONFIG_ERROR

    return render_template(
        "partials/search_result_item.html",
        result=result_view,
        status_message=status_message,
        error_message=error_message,
    )


@app.route("/search/select/<string:entity_type>/<string:mbid>", methods=["GET"])
def resolve_musicbrainz_selection(entity_type: str, mbid: str):
    normalized_mbid = (mbid or "").strip()
    context = _base_artist_context()
    if not normalized_mbid:
        context["error"] = REQUEST_MISSING_ARTIST_MESSAGE
        return _render_artist_response(context)

    try:
        artist_id = _resolve_selection_artist_id(entity_type, normalized_mbid)
    except SearchActionError as exc:
        context["error"] = str(exc)
        return _render_artist_response(context)
    except MusicBrainzClientError:
        context["error"] = FRIENDLY_MUSICBRAINZ_ERROR
        return _render_artist_response(context)
    except LidarrClientError:
        context["error"] = FRIENDLY_LIDARR_ERROR
        return _render_artist_response(context)
    except RuntimeError:
        context["error"] = FRIENDLY_CONFIG_ERROR
        return _render_artist_response(context)

    return _render_artist_response(_load_artist_context(artist_id))


@app.route("/artists/<int:artist_id>", methods=["GET"])
def artist_detail(artist_id: int):
    return _render_artist_response(_load_artist_context(artist_id))


def _load_artist_library() -> Dict[str, Optional[object]]:
    context: Dict[str, Optional[object]] = {
        "artists": [],
        "error": None,
        "empty_state": "Your library is empty. Add an artist from Discover to see it here.",
    }

    try:
        with LidarrClient(_build_client_config()) as client:
            payload_raw = client.get_artists()
    except LidarrClientError:
        context["error"] = FRIENDLY_LIDARR_ERROR
        return context
    except RuntimeError:
        context["error"] = FRIENDLY_CONFIG_ERROR
        return context

    payload = _as_dict_list(payload_raw)
    artist_dtos = []
    for entry in payload:
        try:
            artist_dtos.append(parse_artist_resource(entry))
        except (TypeError, ValueError):
            continue
    entries: List[ArtistLibraryEntry] = [artist_to_library_entry(dto) for dto in artist_dtos]
    entries.sort(key=lambda entry: ((entry.name or "").lower()))
    context["artists"] = entries
    if not entries and not context["error"]:
        context["empty_state"] = "No artists have been imported yet."
    return context


@app.route("/library/artists", methods=["GET"])
def artists_library():
    return _render_artist_library_response(_load_artist_library())


def _load_album_library() -> Dict[str, Optional[object]]:
    context: Dict[str, Optional[object]] = {
        "groups": [],
        "error": None,
        "empty_state": "No albums available yet. Add an artist to see their catalog here.",
    }

    try:
        with LidarrClient(_build_client_config()) as client:
            artist_payload_raw = client.get_artists()
            album_payload_raw = client.get_albums()
    except LidarrClientError:
        context["error"] = FRIENDLY_LIDARR_ERROR
        return context
    except RuntimeError:
        context["error"] = FRIENDLY_CONFIG_ERROR
        return context

    artist_entries = _as_dict_list(artist_payload_raw)
    album_entries = _as_dict_list(album_payload_raw)

    artist_dtos = []
    for entry in artist_entries:
        try:
            artist_dtos.append(parse_artist_resource(entry))
        except (TypeError, ValueError):
            continue
    artist_lookup = {dto.id: (dto.artist_name or "Unknown artist") for dto in artist_dtos if dto.id is not None}

    album_dtos = []
    for entry in album_entries:
        try:
            album_dtos.append(parse_album_resource(entry))
        except (TypeError, ValueError):
            continue
    album_views = [album_to_view_model(dto) for dto in album_dtos]

    grouped_albums: Dict[Optional[int], List[AlbumViewModel]] = {}
    for dto, view in zip(album_dtos, album_views):
        artist_id = dto.artist_id
        grouped_albums.setdefault(artist_id, []).append(view)

    groups: List[ArtistAlbumGroup] = []
    for artist_id, albums in grouped_albums.items():
        sorted_albums = sorted(albums, key=_album_sort_key)
        groups.append(
            ArtistAlbumGroup(
                artist_id=artist_id,
                artist_name=artist_lookup.get(artist_id, "Unknown artist"),
                albums=sorted_albums,
            )
        )

    groups.sort(key=lambda g: (g.artist_name or "").lower())

    context["groups"] = groups
    if not groups and not context["error"]:
        context["empty_state"] = "Lidarr has no albums stored yet."
    return context


@app.route("/library/albums", methods=["GET"])
def albums_library():
    return _render_album_library_response(_load_album_library())


@app.route("/downloads", methods=["GET"])
def downloads_activity():
    return _render_download_activity_response(_load_download_activity())


def _load_download_activity() -> Dict[str, Optional[object]]:
    context: Dict[str, Optional[object]] = {
        "queue_downloads": [],
        "history_downloads": [],
        "downloads": [],
        "error": None,
        "queue_empty_state": "Nothing is downloading right now.",
        "history_empty_state": "No recent activity yet.",
        "failed_empty_state": "No failures detected.",
    }

    try:
        with LidarrClient(_build_client_config()) as client:
            queue_payload_raw = client.get_queue(page_size=50)
            history_payload_raw = client.get_history(page_size=50, sort_direction="descending")
    except LidarrClientError:
        context["error"] = FRIENDLY_LIDARR_ERROR
        return context
    except RuntimeError:
        context["error"] = FRIENDLY_CONFIG_ERROR
        return context

    queue_entries = _as_dict_list(queue_payload_raw)
    if not queue_entries and isinstance(queue_payload_raw, Mapping):
        queue_entries = _as_dict_list(queue_payload_raw.get("records"))

    history_entries = _as_dict_list(history_payload_raw)
    if not history_entries and isinstance(history_payload_raw, Mapping):
        history_entries = _as_dict_list(history_payload_raw.get("records"))

    queue_downloads: List[DownloadViewModel] = [download_from_queue(entry) for entry in queue_entries]

    history_entries.sort(key=_history_sort_key, reverse=True)
    history_downloads: List[DownloadViewModel] = [download_from_history(entry) for entry in history_entries]

    context.update(
        {
            "queue_downloads": queue_downloads,
            "history_downloads": history_downloads,
            "downloads": [*queue_downloads, *history_downloads],
        }
    )
    if not queue_downloads and not history_downloads and not context["error"]:
        context["history_empty_state"] = "No downloads have finished yet."
    return context


def _history_sort_key(entry: Mapping[str, Any]):
    timestamp = _parse_datetime(entry.get("date"))
    if timestamp is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return timestamp


@app.route("/albums/<int:album_id>/request", methods=["POST"])
def request_album(album_id: int):
    artist_id = request.form.get("artist_id")
    try:
        artist_id_int = int(artist_id) if artist_id is not None else None
    except ValueError:
        artist_id_int = None

    if not artist_id_int:
        context = _base_artist_context()
        context["error"] = REQUEST_MISSING_ARTIST_MESSAGE
        return _render_artist_response(context)

    request_error: Optional[str] = None
    try:
        with LidarrClient(_build_client_config()) as client:
            album_payload = client.get_album(album_id)
            album_payload = _as_mapping(album_payload)
            if not album_payload:
                request_error = "We couldn't find that album."
            else:
                album_payload["monitored"] = True
                client.add_album(album_payload)
    except LidarrClientError:
        request_error = FRIENDLY_LIDARR_ERROR
    except RuntimeError:
        request_error = FRIENDLY_CONFIG_ERROR

    context = _load_artist_context(artist_id_int)
    if request_error and not context.get("error"):
        context["error"] = request_error
    return _render_artist_response(context)


if __name__ == "__main__":
    app.run(debug=True)
