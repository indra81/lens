from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

TagKind = Literal["topic", "person", "place", "landmark", "event", "period", "dynasty", "other"]


class IngestIn(BaseModel):
    """Sent by the Telegram/Drive script after it uploads a video."""

    drive_file_id: str = Field(min_length=10, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")
    drive_resource_key: str | None = None
    title: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=10000)
    telegram_channel: str | None = Field(default=None, max_length=200)
    telegram_message_id: int | None = None
    posted_at: datetime | None = None
    # When the video was first published at its source (YouTube's upload date, say), if known.
    uploaded_on: date | None = None
    md5_checksum: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    mime_type: str | None = None
    size_bytes: int | None = None
    # The Drive sub folder the video was uploaded to, if it belongs to a series.
    series_name: str | None = Field(default=None, min_length=1, max_length=300)
    series_folder_id: str | None = Field(default=None, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")


class UploadedOn(BaseModel):
    """When the video was first published; null clears it (lists then use the Drive date)."""
    uploaded_on: date | None = None


class FrameIn(BaseModel):
    """A screenshot a member took from the player: the moment, what it shows (optional) and the
    image as a data URL (JPEG or PNG; the site accepts at most 1 MB per request)."""
    t_s: float = Field(ge=0)
    note: str | None = Field(default=None, max_length=300)
    image: str = Field(min_length=100, max_length=1_000_000)


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    t_s: float | None = Field(default=None, ge=0)


class NoteUpdate(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: TagKind = "topic"
    t_s: float | None = Field(default=None, ge=0)


class TagLocation(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class TagMerge(BaseModel):
    into_tag_id: int


class SongRename(BaseModel):
    """A song on the Music page (its current title and artist) and the name it should have."""
    from_title: str = Field(min_length=1, max_length=300)
    from_artist: str | None = Field(default=None, max_length=300)
    title: str = Field(min_length=1, max_length=300)
    artist: str | None = Field(default=None, max_length=300)


class TagPair(BaseModel):
    tag_a: int
    tag_b: int


class SegmentEdit(BaseModel):
    """An admin's correction of one original transcript line (and its English translation)."""
    text: str = Field(min_length=1, max_length=5000)
    translation: str | None = Field(default=None, max_length=5000)


class SummaryEdit(BaseModel):
    """An admin's correction of a video's summary (the description under the title)."""
    summary: str = Field(max_length=10000)
