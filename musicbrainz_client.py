"""MusicBrainz search client used for high-quality discovery results."""
from __future__ import annotations

from dataclasses import dataclass
from threading import Lock
from time import monotonic, sleep
from typing import Any, Dict, List, Optional

import requests


class MusicBrainzClientError(RuntimeError):
    """Base error for MusicBrainz client failures."""


@dataclass(frozen=True)
class MusicBrainzSearchResult:
    mbid: str
    name: str
    entity_type: str
    artist_credit: Optional[str]
    disambiguation: Optional[str]
    score: Optional[int]
    primary_artist_mbid: Optional[str] = None


class MusicBrainzClient:
    """Thin wrapper around the public MusicBrainz search endpoints."""

    def __init__(
        self,
        *,
        base_url: str = "https://musicbrainz.org/ws/2",
        user_agent: str = "musicseer/0.1 (https://github.com)",
        min_interval_seconds: float = 1.1,
        session: Optional[requests.Session] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._session = session or requests.Session()
        self._session.headers.update({"User-Agent": user_agent})
        self._min_interval = max(0.2, min_interval_seconds)
        self._last_request = 0.0
        self._throttle_lock = Lock()

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "MusicBrainzClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # Public API ------------------------------------------------------------
    def search_artists(self, query: str, *, limit: int = 10, offset: int = 0) -> List[MusicBrainzSearchResult]:
        payload = self._request("artist", query=query, limit=limit, offset=offset)
        artists = payload.get("artists") or []
        return [self._parse_entity(item, "artist") for item in artists if item.get("id")]

    def search_release_groups(self, query: str, *, limit: int = 10, offset: int = 0) -> List[MusicBrainzSearchResult]:
        payload = self._request("release-group", query=query, limit=limit, offset=offset)
        release_groups = payload.get("release-groups") or []
        return [self._parse_entity(item, "release-group") for item in release_groups if item.get("id")]

    def search_recordings(self, query: str, *, limit: int = 10, offset: int = 0) -> List[MusicBrainzSearchResult]:
        payload = self._request("recording", query=query, limit=limit, offset=offset)
        recordings = payload.get("recordings") or []
        return [self._parse_entity(item, "recording") for item in recordings if item.get("id")]

    def lookup_release_group(self, mbid: str, *, includes: Optional[List[str]] = None) -> Dict[str, Any]:
        return self._lookup_entity("release-group", mbid, includes=includes)

    def lookup_recording(self, mbid: str, *, includes: Optional[List[str]] = None) -> Dict[str, Any]:
        return self._lookup_entity("recording", mbid, includes=includes)

    # Internal helpers ------------------------------------------------------
    def _request(self, endpoint: str, *, query: str, limit: int, offset: int) -> Dict[str, Any]:
        if not query:
            return {}
        params = {
            "fmt": "json",
            "query": query,
            "limit": max(1, min(limit, 100)),
            "offset": max(0, offset),
        }
        self._respect_rate_limit()
        url = f"{self._base_url}/{endpoint}"
        try:
            response = self._session.get(url, params=params, timeout=15)
        except requests.Timeout as exc:
            raise MusicBrainzClientError(f"Request to {url} timed out") from exc
        except requests.RequestException as exc:
            raise MusicBrainzClientError(f"Request to {url} failed") from exc
        if response.status_code != 200:
            raise MusicBrainzClientError(
                f"MusicBrainz returned {response.status_code} for {endpoint}: {response.text[:200]}"
            )
        data = response.json()
        return data if isinstance(data, dict) else {}

    def _lookup_entity(self, endpoint: str, mbid: str, *, includes: Optional[List[str]] = None) -> Dict[str, Any]:
        if not mbid:
            return {}
        params: Dict[str, Any] = {"fmt": "json"}
        if includes:
            params["inc"] = "+".join(include for include in includes if include)
        self._respect_rate_limit()
        url = f"{self._base_url}/{endpoint}/{mbid}"
        try:
            response = self._session.get(url, params=params, timeout=15)
        except requests.RequestException as exc:
            raise MusicBrainzClientError(f"Lookup to {url} failed") from exc
        if response.status_code != 200:
            raise MusicBrainzClientError(
                f"MusicBrainz returned {response.status_code} for {endpoint} lookup: {response.text[:200]}"
            )
        data = response.json()
        return data if isinstance(data, dict) else {}

    def _respect_rate_limit(self) -> None:
        with self._throttle_lock:
            now = monotonic()
            elapsed = now - self._last_request
            if elapsed < self._min_interval:
                sleep(self._min_interval - elapsed)
            self._last_request = monotonic()

    def _parse_entity(self, entry: Dict[str, Any], entity_type: str) -> MusicBrainzSearchResult:
        mbid = entry.get("id") or ""
        name = entry.get("title") or entry.get("name") or "Unknown"
        artist_credit = self._join_artist_credit(entry.get("artist-credit"))
        disambiguation = entry.get("disambiguation")
        score = entry.get("score")
        return MusicBrainzSearchResult(
            mbid=mbid,
            name=name,
            entity_type=entity_type,
            artist_credit=artist_credit,
            disambiguation=disambiguation,
            score=int(score) if isinstance(score, int) else None,
            primary_artist_mbid=self._extract_primary_artist_id(entry.get("artist-credit")),
        )

    @staticmethod
    def _join_artist_credit(value: Optional[Any]) -> Optional[str]:
        if not isinstance(value, list):
            return None
        parts: List[str] = []
        for chunk in value:
            if isinstance(chunk, dict):
                name = chunk.get("name") or chunk.get("artist", {}).get("name")
                if name:
                    parts.append(name)
        return ", ".join(parts) if parts else None

    @staticmethod
    def _extract_primary_artist_id(value: Optional[Any]) -> Optional[str]:
        if not isinstance(value, list):
            return None
        for chunk in value:
            if not isinstance(chunk, dict):
                continue
            artist = chunk.get("artist")
            if isinstance(artist, dict):
                mbid = artist.get("id")
                if mbid:
                    return str(mbid)
        return None
