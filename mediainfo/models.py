"""Shared data model for "now playing" media information."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class Artwork:
    """A single image that can be shown for a NowPlaying item."""

    url: str
    # Optional (username, password) needed to fetch this URL, if its host
    # requires the same auth as the source's API (e.g. Kodi).
    auth: Optional[Tuple[str, str]] = None
    # Optional extra request headers needed to fetch this URL - e.g. a
    # Referer some image hosts require for hotlink protection (the Art
    # Institute of Chicago's IIIF server 403s without one). Merged over
    # ImageCache's default headers, never replacing them (see cache.py).
    headers: Optional[Dict[str, str]] = None
    # Human-readable description, e.g. "Poster (fanart.tv)" - used for
    # logging and shown in the web UI.
    label: str = ""
    # True for an artist bio photo (Wikipedia, Last.fm) rather than actual
    # album/cover art - lets outputs that only want to show real album
    # art for music (see Output.music_album_art_only) skip these without
    # relying on fragile label string-matching (labels aren't consistent
    # across sources, e.g. Kodi's own album thumbnail is "Poster (Kodi)").
    is_artist_photo: bool = False
    # True for a generated lyrics word-cloud image (see
    # mediainfo/enrichers/mediadata.py and mediainfo/lyrics_wordcloud.py) -
    # excluded by default (see Output.show_wordclouds) since a dense text
    # overlay doesn't read well on a small LED matrix or photo frame; only
    # WebOutput opts in.
    is_wordcloud: bool = False

    @property
    def is_backdrop(self) -> bool:
        """A wide background picture of a film or series. Every source and
        enricher that adds one labels it "Fanart (<where from>)"."""
        return self.label.startswith("Fanart (")


@dataclass
class NowPlaying:
    """A snapshot of what a source is currently playing."""

    source: str
    media_type: str  # "music" | "movie" | "episode"
    title: str
    subtitle: str = ""
    # Album name, for music (used to look up artwork by name when no
    # MusicBrainz id is available, e.g. for Sonos).
    album: str = ""
    images: List[Artwork] = field(default_factory=list)
    # External ids for enrichers, e.g. {"tmdb": "603", "tvdb": "...", "imdb": "tt0133093"}
    ids: Dict[str, str] = field(default_factory=dict)
    # Season number, for episodes (used to match fanart.tv season posters).
    season: Optional[int] = None
    # Release year, for movies (used by the Ulanzi text output).
    year: Optional[int] = None
    # Bio/plot summary text, e.g. from the Wikipedia enricher.
    summary: str = ""
    # Original-language title when the device title is a local translation,
    # e.g. set by the SVT enricher from SVT's own `originalProgramTitle` field
    # so enrichers like thetvdb can search with it as a fallback.
    original_title: str = ""
    # Studio/network that produced the movie or TV series, e.g. from the
    # Radarr/Sonarr enrichers.
    studio: str = ""
    # Genres, e.g. from the Radarr enricher.
    genres: List[str] = field(default_factory=list)
    # Other albums/songs by the playing artist, e.g. from the Lidarr
    # enricher - "<album> - <track>" pairs, in no particular order.
    discography: List[str] = field(default_factory=list)
    # Artist name for non-music media that is known to be a music/concert
    # programme (e.g. set by the SVT enricher when originalProgramTitle is
    # in "Artist - Title" form) - lets Wikipedia and Last.fm look up artist
    # photos for SVT concert broadcasts without the media_type being "music".
    artist: str = ""
    # Player/device name, for sources that can distinguish between several
    # (e.g. which Logitech Media Server player, or which Spotify Connect
    # device) - purely informational today (not read by any output yet).
    device: str = ""
    # Audience rating (0-10), e.g. from the TMDb enricher.
    rating: Optional[float] = None
    # How far into the track/episode playback currently is, and its total
    # length, in seconds - only populated by sources that can report it
    # (e.g. Kodi). None means "unknown", not "at the start".
    position_seconds: Optional[float] = None
    duration_seconds: Optional[float] = None
    # Plain lyrics text, e.g. from a future LRCLIB/.lrc/embedded-metadata
    # TextEnricher (see mediainfo/enrichers/text_base.py). Empty when not
    # looked up or unavailable - never populated if the licensing/source
    # situation is unclear (see roadmap item 8).
    lyrics: str = ""
    # Time-synced lyrics, raw LRC-formatted text ("[mm:ss.xx]line" per
    # line) - left for an output to parse if it wants to highlight the
    # current line, rather than parsed into a structured type here.
    synced_lyrics: str = ""
    # Free-form AI-generated text, e.g. from a future local Ollama-backed
    # TextEnricher (see roadmap item 9) - keyed by whatever the enricher
    # calls its own output ("mood", "fun_fact", "context", ...) rather than
    # fixed fields, since the exact set is still to be decided.
    ai_text: Dict[str, str] = field(default_factory=dict)
    # Top-billed cast (movies/TV), e.g. from the TMDb enricher's optional
    # credits fetch (enrichers.tmdb.fetch_cast) - each
    # {"name", "character", "photo_url"}; photo_url is "" when TMDb has
    # no headshot for that person.
    cast: List[Dict[str, str]] = field(default_factory=list)

    # Stable provider ID where available. Never derive identity from ids:
    # enrichers add to that mapping after routing and history selection.
    track_id: str = ""
    _source_identity: Optional[tuple] = field(default=None, repr=False, compare=False)
    source_artwork: tuple = field(default=(), repr=False, compare=False)

    def capture_source(self) -> None:
        """Snapshot the source before title cleanup or in-place enrichment."""
        if self._source_identity is not None:
            return
        self._source_identity = self.identity
        self.source_artwork = tuple(a.url for a in self.images)

    def has_new_artwork(self, previous: "NowPlaying") -> bool:
        # A transient empty poll for the same item shouldn't erase good art.
        return bool(self.source_artwork and self.source_artwork != previous.source_artwork)

    @property
    def identity(self) -> tuple:
        """Fields that define whether two snapshots represent the same thing.

        Deliberately excludes `images`: identity means "what's playing", not
        "which image is currently shown" (so image rotation doesn't trigger
        re-enrichment or output updates as if the media had changed).
        """
        if self._source_identity is not None:
            return self._source_identity
        if self.media_type == "music":
            if self.track_id:
                return (self.source, "music", self.track_id, "id")
            return (self.source, "music", self.title, self.subtitle, self.album)
        return (self.source, self.title, self.subtitle)
