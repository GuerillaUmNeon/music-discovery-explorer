# Music Discovery Explorer

## Artist discovery modes

- **MusicBrainz database**: the original workflow. Searches the MusicBrainz database, with optional Koito personal-listen include/exclude filters.
- **Koito library**: fetches all-time Koito top-artist pages, then retrieves MusicBrainz metadata for those MBIDs and applies the same filters.

## Data sources

- MusicBrainz PostgreSQL: artist metadata, tags, origin, type, record-label relationships and ratings.
- Koito: personal artist list and personal listen counts.
- ListenBrainz: global artist popularity only.


## Major-label filter

The major-label filter uses MusicBrainz artist-label `recording contract` relationships.
It starts from the three major groups (Universal Music Group, Sony Music Entertainment,
and Warner Music Group), then follows MusicBrainz label-label `label ownership` and
`imprint` relationships to include subsidiary labels and imprints. The result depends
on the relationships present in your local MusicBrainz database; incomplete or missing
relationships will not be inferred from outside corporate directories. Historical
relationships are treated as qualifying as well.

## Environment

```env
MB_DATABASE_URL=postgresql://musicbrainz:musicbrainz@musicbrainz-docker-db-1:5432/musicbrainz_db?options=-csearch_path%3Dmusicbrainz
LISTENBRAINZ_API=https://api.listenbrainz.org/1
KOITO_API=http://192.168.1.22:4110
KOITO_TOKEN=
```

`KOITO_API` is the Koito server base URL. The app adds `/apis/web/v1/top/artists`.

## Database notes

The country resolver uses `l_area_area` parent-child relationships and `iso_3166_1`. It currently expects the MusicBrainz area relationship type name to be `part of`. Verify it in PostgreSQL:

```sql
SELECT lt.id, lt.name, COUNT(*) AS relationship_count
FROM musicbrainz.l_area_area la
JOIN musicbrainz.link l ON l.id = la.link
JOIN musicbrainz.link_type lt ON lt.id = l.link_type
WHERE la.entity0 = 81 AND la.entity1 = 326
GROUP BY lt.id, lt.name;
```

If the relationship name differs in your database, update `lt.name = 'part of'` in `db.py` to the exact returned name.

## Run

```bash
docker compose up -d --build
```
