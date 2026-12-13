import os
from datetime import date

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from db import get_connection, search_artists, get_genres
from listen_sources import get_koito_artist_listens, get_artist_popularity

load_dotenv()

st.set_page_config(
    page_title="Music Discovery Explorer",
    page_icon="🎧",
    layout="wide",
)

st.title("🎧 Music Discovery Explorer")
st.caption(
    "Discover artists from MusicBrainz or start with your personal Koito library. "
    "ListenBrainz supplies global popularity."
)

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("Artist source")
    source_mode = st.radio(
        "Start discovery from",
        ["MusicBrainz database", "Koito library"],
        help=(
            "MusicBrainz database preserves the original workflow. "
            "Koito library starts with every artist in your personal Koito history."
        ),
    )

    st.header("Database")
    db_url = st.text_input(
        "MusicBrainz PostgreSQL URL",
        value=os.getenv(
            "MB_DATABASE_URL",
            "postgresql://musicbrainz:musicbrainz@localhost:5432/musicbrainz_db",
        ),
        type="password",
    )
    st.caption("Use a read-only database account if possible.")

    st.header("Artist filters")
    ended_choice = st.selectbox(
        "Artist status", ["Either", "Ended only", "Not ended only"]
    )
    europe_choice = st.selectbox(
        "Geography", ["Anywhere", "Europe only", "Outside Europe"]
    )
    artist_type = st.selectbox("Artist type", ["Any", "Group", "Person"])
    major_label_filter = st.selectbox(
        "Major-label affiliation",
        ["Any", "Only major-label artists", "Exclude major-label artists"],
        help=(
            "Uses MusicBrainz recording-contract relationships with Universal Music Group, "
            "Sony Music Entertainment, or Warner Music Group. Includes labels linked "
            "under those groups through MusicBrainz subsidiary and imprint relationships."
        ),
    )

    st.subheader("Band / artist formation year")
    current_year = date.today().year
    formation_years = st.columns(2)
    with formation_years[0]:
        formation_year_from = st.number_input(
            "From year", min_value=1000, max_value=current_year, value=1900, step=1
        )
    with formation_years[1]:
        formation_year_to = st.number_input(
            "To year", min_value=1000, max_value=current_year, value=current_year, step=1
        )
    include_unknown_formation_year = st.checkbox(
        "Include bands / artists with no creation date", value=True,
        help="When unchecked, results without a MusicBrainz begin date are excluded."
    )
    if formation_year_from > formation_year_to:
        st.warning("The formation year start must be earlier than or equal to the end year.")

    genre_options = []
    try:
        conn_for_genres = get_connection(db_url)
        genre_options = get_genres(conn_for_genres)
        conn_for_genres.close()
    except Exception as exc:
        st.warning(f"Could not load genre list: {exc}")

    selected_genres = st.multiselect(
        "Genres / tags",
        genre_options,
        help="Uses MusicBrainz artist tags. Tags are community supplied.",
    )
    genre_mode = st.radio(
        "Genre matching",
        ["Any selected genre", "All selected genres"],
        horizontal=True,
    )
    min_tag_count = 1  # Keep the tag-vote threshold fixed at 1; no UI control.
    st.header("Koito personal listens")
    koito_url = st.text_input(
        "Koito base URL",
        value=os.getenv("KOITO_API", ""),
        help="Example: http://192.168.1.22:4110",
    )
    koito_token = st.text_input(
        "Koito API token (optional)",
        value=os.getenv("KOITO_TOKEN", ""),
        type="password",
    )
    if source_mode == "Koito library":
        koito_artist_limit = st.number_input(
            "Koito artists to load",
            min_value=100,
            max_value=100000,
            value=1000,
            step=100,
            help=(
                "Loads this many of your highest-listened artists from Koito. "
                "The app requests additional Koito pages until this limit is reached "
                "or Koito has no more pages."
            ),
        )
    else:
        koito_artist_limit = 100

    if source_mode == "MusicBrainz database":
        listen_filter = st.selectbox(
            "Personal listening filter",
            [
                "All artists",
                "Only artists in my listens",
                "Exclude artists in my listens",
            ],
        )
        min_listens = st.number_input(
            "Minimum personal listens",
            min_value=1,
            value=1,
            step=1,
        )
    else:
        listen_filter = "Only artists in my listens"
        min_listens = st.number_input(
            "Minimum personal listens",
            min_value=1,
            value=1,
            step=1,
            help="Koito artists below this personal listen count are excluded.",
        )

    st.header("ListenBrainz global popularity")
    lb_url = st.text_input(
        "ListenBrainz API base",
        value=os.getenv("LISTENBRAINZ_API", "https://api.listenbrainz.org/1"),
    )
    include_lb_popularity = st.checkbox(
        "Fetch global ListenBrainz popularity", value=True
    )

    sort_by = st.selectbox(
        "Sort results by",
        [
            "ListenBrainz global listens",
            "ListenBrainz unique listeners",
            "My listening count",
            "Artist name",
        ],
    )
    limit = st.number_input(
        "Maximum results", min_value=25, max_value=10000, value=250, step=25
    )

    run = st.button(
        "🔎 Find artists",
        type="primary",
        use_container_width=True,
    )

st.markdown(
    "**MusicBrainz** supplies artist metadata, tags, origins and ratings. "
    "**Koito** supplies your personal artist list and listen counts. "
    "**ListenBrainz** supplies global artist popularity."
)

# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
if run:
    try:
        if source_mode == "Koito library" or listen_filter != "All artists":
            if not koito_url.strip():
                st.error("Enter your Koito base URL, for example http://192.168.1.22:4110.")
                st.stop()

            with st.spinner("Loading all-time artists from Koito..."):
                listen_map = get_koito_artist_listens(
                    koito_url.strip(),
                    token=koito_token.strip(),
                    max_artists=int(koito_artist_limit),
                )

            if not listen_map:
                st.error(
                    "Koito returned no artists. Check the Koito URL and its "
                    "/apis/web/v1/top/artists endpoint."
                )
                st.stop()
        else:
            listen_map = {}

        # In Koito mode, only ask MusicBrainz for artists represented in Koito.
        # In database mode, the optional personal-listens filter is also applied
        # inside SQL, before LIMIT, avoiding the old 'first N artists' problem.
        artist_mbids = None
        exclude_artist_mbids = None

        if source_mode == "Koito library":
            artist_mbids = [
                mbid for mbid, count in listen_map.items()
                if count >= int(min_listens)
            ]
        elif listen_filter == "Only artists in my listens":
            artist_mbids = [
                mbid for mbid, count in listen_map.items()
                if count >= int(min_listens)
            ]
        elif listen_filter == "Exclude artists in my listens":
            exclude_artist_mbids = list(listen_map.keys())

        params = {
            "ended": {
                "Either": None,
                "Ended only": True,
                "Not ended only": False,
            }[ended_choice],
            "europe": {
                "Anywhere": None,
                "Europe only": True,
                "Outside Europe": False,
            }[europe_choice],
            "formation_year_from": int(formation_year_from),
            "formation_year_to": int(formation_year_to),
            "include_unknown_formation_year": bool(include_unknown_formation_year),
            "artist_type": {
                "Any": None,
                "Group": "Group",
                "Person": "Person",
            }[artist_type],
            "major_label_filter": major_label_filter,
            "genres": selected_genres,
            "genre_mode": genre_mode,
            "min_tag_count": int(min_tag_count),
            "limit": int(limit),
            "artist_mbids": artist_mbids,
            "exclude_artist_mbids": exclude_artist_mbids,
        }

        with get_connection(db_url) as conn:
            df = search_artists(conn, params)

        if not df.empty:
            df["mbid"] = df["mbid"].str.lower()

        df["personal_listens"] = (
            df["mbid"].map(listen_map).fillna(0).astype("int64")
            if listen_map
            else 0
        )

        # Personal-listens exclusion remains a postcondition as a safeguard.
        if source_mode == "MusicBrainz database":
            if listen_filter == "Only artists in my listens":
                df = df[df["personal_listens"] >= int(min_listens)]
            elif listen_filter == "Exclude artists in my listens":
                df = df[df["personal_listens"] == 0]

        # In Koito mode, report how many Koito MBIDs had no matching MB row.
        if source_mode == "Koito library":
            matched_mbids = set(df["mbid"].dropna()) if not df.empty else set()
            eligible_koito_mbids = {
                mbid for mbid, count in listen_map.items()
                if count >= int(min_listens)
            }
            st.info(
                f"Koito artists loaded: {len(listen_map):,}. "
                f"Koito artists meeting the personal-listen threshold: "
                f"{len(eligible_koito_mbids):,}. "
                f"MusicBrainz matches shown after filters: {len(matched_mbids):,}. "
                "Increasing the Koito load limit fetches more pages; it does not "
                "guarantee that every Koito MBID exists in this MusicBrainz database."
            )

        if include_lb_popularity and not df.empty:
            with st.spinner("Fetching ListenBrainz global artist popularity..."):
                popularity = get_artist_popularity(
                    lb_url,
                    df["mbid"].dropna().tolist(),
                )
            df["lb_total_listens"] = df["mbid"].map(
                {k: v.get("total_listen_count") for k, v in popularity.items()}
            )
            df["lb_unique_listeners"] = df["mbid"].map(
                {k: v.get("total_user_count") for k, v in popularity.items()}
            )
        else:
            df["lb_total_listens"] = pd.NA
            df["lb_unique_listeners"] = pd.NA

        if not df.empty:
            if sort_by == "My listening count":
                df = df.sort_values(
                    ["personal_listens", "lb_total_listens"],
                    ascending=False,
                    na_position="last",
                )
            elif sort_by == "ListenBrainz global listens":
                df = df.sort_values(
                    ["lb_total_listens", "lb_unique_listeners"],
                    ascending=False,
                    na_position="last",
                )
            elif sort_by == "ListenBrainz unique listeners":
                df = df.sort_values(
                    ["lb_unique_listeners", "lb_total_listens"],
                    ascending=False,
                    na_position="last",
                )
            elif sort_by == "Artist name":
                df = df.sort_values(["name"], ascending=True)

        st.session_state["results"] = df
        st.session_state["result_source"] = source_mode

    except Exception as exc:
        st.error(f"Search failed: {exc}")
        st.exception(exc)

# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
if "results" in st.session_state:
    df = st.session_state["results"]
    result_source = st.session_state.get("result_source", "MusicBrainz database")

    st.subheader(f"{len(df):,} artists found")
    st.caption(f"Starting source: {result_source}")

    if df.empty:
        st.info(
            "No matches. Try relaxing the filters, lowering the minimum personal "
            "listens, or checking whether the selected Koito artists have MusicBrainz IDs."
        )
    else:
        display = df.copy()

        st.dataframe(
            display[
                [
                    "name",
                    "country",
                    "ended",
                    "type",
                    "genres",
                    "lb_total_listens",
                    "lb_unique_listeners",
                    "personal_listens",
                ]
            ],
            use_container_width=True,
            hide_index=True,
            column_config={
                "lb_total_listens": st.column_config.NumberColumn(
                    "LB global listens", format="%d"
                ),
                "lb_unique_listeners": st.column_config.NumberColumn(
                    "LB unique listeners", format="%d"
                ),
                "personal_listens": st.column_config.NumberColumn(
                    "Your listens", format="%d"
                ),
            },
        )

        csv = df.to_csv(index=False).encode("utf-8")
        st.download_button(
            "⬇️ Download CSV",
            csv,
            "music_discovery_results.csv",
            "text/csv",
        )
else:
    st.info("Choose an artist source and filters in the sidebar, then click **Find artists**.")
