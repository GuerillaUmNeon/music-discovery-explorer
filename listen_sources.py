import requests


TIMEOUT = 30
BATCH_SIZE = 100
KOITO_MAX_PAGES = 10000


def get_koito_artist_listens(
    api_base: str, username=None, token: str = "", max_artists: int | None = None
) -> dict:
    """
    Fetch every page of Koito's all-time top artists.

    Confirmed Koito endpoint:
      GET {api_base}/apis/web/v1/top/artists?period=all_time&page=N

    Confirmed response shape:
      {"items": [{"item": {
          "musicbrainz_id": "...",
          "name": "...",
          "listen_count": 123
      }, "rank": 1}]}

    Returns:
      {lowercase_musicbrainz_mbid: personal_listen_count}

    `username` is accepted for backwards compatibility but is not used by
    this Koito web endpoint.
    """
    base = api_base.rstrip("/")
    suffix = "/apis/web/v1/top/artists"
    url = base if base.endswith(suffix) else f"{base}{suffix}"

    headers = {
        "Accept": "application/json",
        "User-Agent": "MusicDiscoveryExplorer/0.4",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    result = {}
    previous_page_signature = None
    repeated_page_count = 0

    for page in range(KOITO_MAX_PAGES):
        response = requests.get(
            url,
            headers=headers,
            params={"period": "all_time", "page": page},
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        payload = response.json()
        entries = payload.get("items", [])

        if not isinstance(entries, list) or not entries:
            break

        # Some Koito deployments can return a repeated page once while the
        # pagination cache catches up. Do not stop on the first duplicate:
        # later pages may contain new artists. Deduplicate MBIDs in `result`.
        page_signature = tuple(
            str((entry.get("item") or {}).get("musicbrainz_id", ""))
            for entry in entries
            if isinstance(entry, dict)
        )
        if page_signature == previous_page_signature:
            repeated_page_count += 1
        else:
            repeated_page_count = 0
        previous_page_signature = page_signature

        for entry in entries:
            if not isinstance(entry, dict):
                continue

            artist = entry.get("item") or {}
            if not isinstance(artist, dict):
                continue

            mbid = artist.get("musicbrainz_id")
            if not mbid:
                continue

            try:
                listen_count = int(artist.get("listen_count") or 0)
            except (TypeError, ValueError):
                continue

            mbid = str(mbid).strip().lower()
            if mbid:
                result[mbid] = max(result.get(mbid, 0), listen_count)

        # Koito explicitly tells the web client whether another page exists.
        # Respect that signal rather than assuming a single page is complete.
        has_next_page = payload.get("has_next_page")
        if has_next_page is False:
            break

        # Avoid an endless loop if Koito or an intermediary gets stuck serving
        # the same page repeatedly, while tolerating an isolated duplicate.
        if repeated_page_count >= 3:
            raise RuntimeError(
                f"Koito returned the same artist page repeatedly at page {page}. "
                "Pagination appears stuck; check the Koito API/cache."
            )

        if max_artists is not None and len(result) >= max_artists:
            break

    # Koito pages are ordered by listen count; enforce the requested cap
    # after de-duplicating MBIDs, preserving the highest-listened artists.
    if max_artists is not None:
        result = dict(
            sorted(result.items(), key=lambda item: item[1], reverse=True)[:max_artists]
        )

    return result


def get_artist_popularity(api_base: str, artist_mbids: list[str]) -> dict:
    """
    Return ListenBrainz global popularity keyed by artist MBID.

    Uses POST /popularity/artist in batches.
    """
    url = f"{api_base.rstrip('/')}/popularity/artist"
    result = {}

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "MusicDiscoveryExplorer/0.4",
    }

    ids = list(dict.fromkeys(
        str(mbid).strip().lower()
        for mbid in artist_mbids
        if mbid
    ))

    for offset in range(0, len(ids), BATCH_SIZE):
        batch = ids[offset:offset + BATCH_SIZE]
        response = requests.post(
            url,
            json={"artist_mbids": batch},
            headers=headers,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

        payload = response.json()
        if isinstance(payload, dict):
            rows = payload.get("payload", payload.get("artists", []))
        else:
            rows = payload

        for row in rows or []:
            mbid = row.get("artist_mbid")
            if mbid:
                result[str(mbid).lower()] = {
                    "total_listen_count": row.get("total_listen_count"),
                    "total_user_count": row.get("total_user_count"),
                }

    return result
