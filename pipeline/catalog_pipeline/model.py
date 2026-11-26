from __future__ import annotations

from dataclasses import asdict, dataclass, field

# Must match the Swift MediaType raw values in BookCore.
MEDIA_TYPES = ("movie", "tvShow", "anime", "animatedShow", "videoGame", "book")


@dataclass
class RawItem:
    """One item as fetched from a source, before embedding."""

    id: str                       # stable, source-prefixed: "tmdb-movie-603", "anilist-21", "igdb-1942", "ol-OL27448W"
    title: str
    media_type: str               # one of MEDIA_TYPES
    year: int | None = None
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)       # keywords, themes, subjects
    synopsis: str = ""
    creators: list[str] = field(default_factory=list)   # authors for books
    image: str | None = None
    popularity: float = 0.0       # higher = more popular, only compared within one media type
    external_ids: dict[str, str] = field(default_factory=dict)  # kept for v3 account imports

    def __post_init__(self) -> None:
        if self.media_type not in MEDIA_TYPES:
            raise ValueError(f"Unknown media type {self.media_type!r} for {self.id}")

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> "RawItem":
        return cls(**data)
