"""Lidarr API client derived from vorgabe.json (OpenAPI 3.0.4).

This module focuses on non-destructive catalog operations required for the
stateless Overseerr-like UI: artist discovery, catalog inspection, and album
requests.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional

import requests


class LidarrClientError(RuntimeError):
    """Base error for Lidarr client failures."""


class LidarrAuthenticationError(LidarrClientError):
    """Raised when Lidarr rejects the provided X-Api-Key."""


class LidarrNotFoundError(LidarrClientError):
    """Raised when Lidarr returns 404 for a requested resource."""


class LidarrServerError(LidarrClientError):
    """Raised when Lidarr responds with a 5xx status."""


@dataclass(frozen=True)
class LidarrClientConfig:
    base_url: str
    api_key: str
    timeout: Optional[float] = 10.0
    user_agent: str = "musicseer/0.1"


class LidarrClient:
    """Thin wrapper around Lidarr's HTTP API as defined in vorgabe.json."""

    def __init__(self, config: LidarrClientConfig):
        if not config.base_url:
            raise ValueError("base_url is required")
        if not config.api_key:
            raise ValueError("api_key is required")

        self._config = config
        self._base_url = config.base_url.rstrip("/")
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-Api-Key": config.api_key,
                "User-Agent": config.user_agent,
            }
        )

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "LidarrClient":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def artist_lookup(self, term: str) -> Any:
        """GET /api/v1/artist/lookup (term is optional per spec)."""
        params = {"term": term} if term else None
        return self._request("GET", "/api/v1/artist/lookup", params=params)

    def album_lookup(self, term: str) -> Any:
        """GET /api/v1/album/lookup (term is optional per spec)."""
        params = {"term": term} if term else None
        return self._request("GET", "/api/v1/album/lookup", params=params)

    def get_artist(self, artist_id: int) -> Any:
        """Retrieve a single artist via GET /api/v1/artist/{id}."""
        if artist_id is None:
            raise ValueError("artist_id is required")
        return self._request("GET", f"/api/v1/artist/{artist_id}")

    def get_artists(self, mb_id: Optional[str] = None) -> Any:
        """List all artists via GET /api/v1/artist."""
        params = {"mbId": mb_id} if mb_id else None
        return self._request("GET", "/api/v1/artist", params=params)

    def get_albums_by_artist(
        self,
        artist_id: int,
        *,
        include_all_artist_albums: Optional[bool] = None,
    ) -> Any:
        """List albums via GET /api/v1/album filtered by artistId."""
        if artist_id is None:
            raise ValueError("artist_id is required")

        params: Dict[str, Any] = {"artistId": artist_id}
        if include_all_artist_albums is not None:
            params["includeAllArtistAlbums"] = include_all_artist_albums
        return self._request("GET", "/api/v1/album", params=params)

    def get_albums(self) -> Any:
        """Retrieve every album via GET /api/v1/album."""
        return self._request("GET", "/api/v1/album")

    def get_album(self, album_id: int) -> Any:
        """Retrieve a single album via GET /api/v1/album/{id}."""
        if album_id is None:
            raise ValueError("album_id is required")
        return self._request("GET", f"/api/v1/album/{album_id}")

    def add_album(self, album_payload: Dict[str, Any]) -> Any:
        """Submit an album request through POST /api/v1/album."""
        if not isinstance(album_payload, dict):
            raise ValueError("album_payload must be a dict matching AlbumResource")
        return self._request("POST", "/api/v1/album", json=album_payload)

    def add_artist(self, artist_payload: Dict[str, Any]) -> Any:
        """Add an artist via POST /api/v1/artist."""
        if not isinstance(artist_payload, dict):
            raise ValueError("artist_payload must be a dict matching ArtistResource")
        return self._request("POST", "/api/v1/artist", json=artist_payload)

    def get_queue(
        self,
        *,
        page: Optional[int] = 1,
        page_size: Optional[int] = 50,
        sort_direction: Optional[str] = None,
    ) -> Any:
        """Retrieve the Lidarr queue via GET /api/v1/queue."""
        params: Dict[str, Any] = {}
        if page is not None:
            params["page"] = page
        if page_size is not None:
            params["pageSize"] = page_size
        if sort_direction:
            params["sortDirection"] = sort_direction
        return self._request("GET", "/api/v1/queue", params=params or None)

    def get_history(
        self,
        *,
        page: Optional[int] = 1,
        page_size: Optional[int] = 50,
        sort_direction: Optional[str] = "descending",
    ) -> Any:
        """Retrieve recent activity via GET /api/v1/history."""
        params: Dict[str, Any] = {}
        if page is not None:
            params["page"] = page
        if page_size is not None:
            params["pageSize"] = page_size
        if sort_direction:
            params["sortDirection"] = sort_direction
        return self._request("GET", "/api/v1/history", params=params or None)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
    ) -> Any:
        url = f"{self._base_url}{path}"
        timeout = self._config.timeout
        try:
            response = self._session.request(
                method,
                url,
                params=params,
                json=json,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise LidarrClientError(f"Request to {url} failed") from exc

        if response.status_code == 401:
            raise LidarrAuthenticationError("Invalid or unauthorized X-Api-Key")
        if response.status_code == 404:
            raise LidarrNotFoundError(f"Resource not found at {path}")
        if 500 <= response.status_code < 600:
            raise LidarrServerError(
                f"Lidarr server error ({response.status_code}) for {path}"
            )
        if not 200 <= response.status_code < 300:
            raise LidarrClientError(
                f"Unexpected status {response.status_code} for {path}: {response.text}"
            )

        if not response.content:
            return None
        content_type = response.headers.get("Content-Type", "")
        if "application/json" in content_type or "text/json" in content_type:
            return response.json()
        return response.content

    def bulk_get_albums(
        self,
        album_ids: Iterable[int],
        *,
        include_all_artist_albums: Optional[bool] = None,
    ) -> Any:
        """Convenience helper for GET /api/v1/album with albumIds query."""
        ids = list(album_ids)
        if not ids:
            raise ValueError("album_ids must contain at least one id")
        params: Dict[str, Any] = {"albumIds": ids}
        if include_all_artist_albums is not None:
            params["includeAllArtistAlbums"] = include_all_artist_albums
        return self._request("GET", "/api/v1/album", params=params)
