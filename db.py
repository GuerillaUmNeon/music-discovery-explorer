import psycopg
import pandas as pd


# ISO 3166-1 alpha-2 codes for Europe, including commonly grouped
# transcontinental countries.
EUROPE_ISO_CODES = [
    "AL", "AD", "AT", "BY", "BE", "BA", "BG", "HR", "CY", "CZ",
    "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IS", "IE", "IT",
    "LV", "LI", "LT", "LU", "MT", "MD", "MC", "ME", "NL", "MK",
    "NO", "PL", "PT", "RO", "SM", "RS", "SK", "SI", "ES", "SE",
    "CH", "TR", "UA", "GB", "VA", "GE", "AM", "AZ", "RU",
]


def get_connection(url: str):
    return psycopg.connect(url, connect_timeout=8)


def get_genres(conn):
    """Return distinct artist tags available in the MusicBrainz database."""
    with conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT t.name
            FROM artist_tag at
            JOIN tag t ON t.id = at.tag
            WHERE at.count > 0
            ORDER BY t.name
        """)
        return [row[0] for row in cur.fetchall()]


def search_artists(conn, p):
    """
    Search MusicBrainz artists.

    Optional p keys:
      artist_mbids: restrict results to these MBIDs (Koito-first mode / only listened)
      exclude_artist_mbids: exclude these MBIDs (database mode)
    """
    clauses = ["a.name IS NOT NULL"]
    args = []

    if p.get("artist_mbids") is not None:
        mbids = [str(x).lower() for x in p["artist_mbids"] if x]
        if not mbids:
            return pd.DataFrame(columns=[
                "mbid", "name", "country", "ended", "type", "genres",
            ])
        clauses.append("lower(a.gid::text) = ANY(%s)")
        args.append(mbids)

    excluded = p.get("exclude_artist_mbids")
    if excluded:
        excluded = [str(x).lower() for x in excluded if x]
        clauses.append("NOT (lower(a.gid::text) = ANY(%s))")
        args.append(excluded)

    if p.get("ended") is not None:
        clauses.append("a.ended = %s")
        args.append(p["ended"])

    formation_year_from = p.get("formation_year_from")
    formation_year_to = p.get("formation_year_to")
    if formation_year_from is not None and formation_year_to is not None:
        if formation_year_from > formation_year_to:
            raise ValueError("Formation year start must not be after end year.")
        if p.get("include_unknown_formation_year", True):
            clauses.append(
                "(a.begin_date_year BETWEEN %s AND %s OR a.begin_date_year IS NULL)"
            )
            args.extend([formation_year_from, formation_year_to])
        else:
            clauses.append("a.begin_date_year BETWEEN %s AND %s")
            args.extend([formation_year_from, formation_year_to])

    if p.get("artist_type"):
        clauses.append("atp.name = %s")
        args.append(p["artist_type"])

    major_label_filter = p.get("major_label_filter", "Any")
    major_label_roots = [
        "universal music group",
        "sony music entertainment",
        "warner music group",
    ]
    if major_label_filter in ("Only major-label artists", "Exclude major-label artists"):
        major_label_exists = """
            EXISTS (
                WITH RECURSIVE major_label_tree(label_id) AS (
                    SELECT l0.id
                    FROM label l0
                    WHERE lower(l0.name) = ANY(%s)

                    UNION

                    SELECT child_link.entity1
                    FROM major_label_tree parent_label
                    JOIN l_label_label child_link
                        ON child_link.entity0 = parent_label.label_id
                    JOIN link label_relation
                        ON label_relation.id = child_link.link
                    JOIN link_type label_relation_type
                        ON label_relation_type.id = label_relation.link_type
                       AND label_relation_type.name IN ('label ownership', 'imprint')
                )
                SELECT 1
                FROM l_artist_label artist_label_link
                JOIN link artist_label_relation
                    ON artist_label_relation.id = artist_label_link.link
                JOIN link_type artist_label_relation_type
                    ON artist_label_relation_type.id = artist_label_relation.link_type
                   AND artist_label_relation_type.name = 'recording contract'
                JOIN major_label_tree major_label
                    ON major_label.label_id = artist_label_link.entity1
                WHERE artist_label_link.entity0 = a.id
            )
        """
        if major_label_filter == "Only major-label artists":
            clauses.append(major_label_exists)
        else:
            clauses.append(f"NOT ({major_label_exists})")
        args.append(major_label_roots)

    if p.get("europe") is not None:
        if p["europe"]:
            clauses.append("origin_country.code = ANY(%s)")
        else:
            clauses.append(
                "(origin_country.code IS NULL OR NOT (origin_country.code = ANY(%s)))"
            )
        args.append(EUROPE_ISO_CODES)

    genre_join = ""
    if p.get("genres"):
        if p.get("genre_mode") == "All selected genres":
            clauses.append("""
                a.id IN (
                    SELECT at2.artist
                    FROM artist_tag at2
                    JOIN tag t2 ON t2.id = at2.tag
                    WHERE t2.name = ANY(%s)
                      AND at2.count >= %s
                    GROUP BY at2.artist
                    HAVING COUNT(DISTINCT t2.name) = %s
                )
            """)
            args.extend([
                p["genres"],
                p.get("min_tag_count", 1),
                len(p["genres"]),
            ])
        else:
            genre_join = """
                JOIN artist_tag selected_at
                    ON selected_at.artist = a.id
                JOIN tag selected_tag
                    ON selected_tag.id = selected_at.tag
            """
            clauses.append("selected_tag.name = ANY(%s)")
            clauses.append("selected_at.count >= %s")
            args.extend([p["genres"], p.get("min_tag_count", 1)])

    where_sql = " AND ".join(clauses)

    sql = f"""
        SELECT
            a.gid::text AS mbid,
            a.name,
            COALESCE(
                origin_country.country_name,
                origin_area.name,
                current_area.name
            ) AS country,
            a.ended,
            atp.name AS type,
            COALESCE(string_agg(DISTINCT all_tags.name, ', '), '') AS genres

        FROM artist a

        LEFT JOIN artist_type atp
            ON atp.id = a.type

        LEFT JOIN area origin_area
            ON origin_area.id = a.begin_area

        LEFT JOIN area current_area
            ON current_area.id = a.area

        /*
         * MusicBrainz area relationship direction:
         * entity0 = parent, entity1 = child.
         * Follow "part of" links upward to an ISO 3166-1 country.
         *
         * Start with begin_area (origin); fall back to current area.
         */
        LEFT JOIN LATERAL (
            WITH RECURSIVE area_parents AS (
                SELECT
                    src.area_id,
                    src.priority,
                    src.area_id AS current_area,
                    0 AS depth,
                    ARRAY[src.area_id] AS visited
                FROM (
                    VALUES
                        (a.begin_area, 0),
                        (a.area, 1)
                ) AS src(area_id, priority)
                WHERE src.area_id IS NOT NULL

                UNION ALL

                SELECT
                    ap.area_id,
                    ap.priority,
                    area_link.entity0 AS current_area,
                    ap.depth + 1,
                    ap.visited || area_link.entity0
                FROM area_parents ap
                JOIN l_area_area area_link
                    ON area_link.entity1 = ap.current_area
                JOIN link mb_link
                    ON mb_link.id = area_link.link
                JOIN link_type lt
                    ON lt.id = mb_link.link_type
                   AND lt.name = 'part of'
                WHERE NOT area_link.entity0 = ANY(ap.visited)
            )
            SELECT
                iso.code,
                country.name AS country_name
            FROM area_parents ap
            JOIN area country
                ON country.id = ap.current_area
            JOIN iso_3166_1 iso
                ON iso.area = country.id
            WHERE country.type = 1
            ORDER BY ap.priority, ap.depth
            LIMIT 1
        ) origin_country ON TRUE

        LEFT JOIN artist_tag all_at
            ON all_at.artist = a.id

        LEFT JOIN tag all_tags
            ON all_tags.id = all_at.tag

        {genre_join}

        WHERE {where_sql}

        GROUP BY
            a.id,
            a.gid,
            a.name,
            origin_country.country_name,
            origin_area.name,
            current_area.name,
            a.ended,
            atp.name

        ORDER BY
            a.name

        LIMIT %s
    """

    args.append(p["limit"])

    with conn.cursor() as cur:
        cur.execute(sql, args)
        columns = [description.name for description in cur.description]
        rows = cur.fetchall()

    return pd.DataFrame(rows, columns=columns)
