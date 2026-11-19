"""
transcribe/schemas.py — data shapes for transcripts (saved as transcript.json next to the video).
"""

from pathlib import Path

from pydantic import BaseModel


class Word(BaseModel):
    """One spoken word with its start/end time in seconds."""

    text: str
    start: float
    end: float


class Segment(BaseModel):
    """A sentence-like chunk Whisper produced (several words)."""

    start: float
    end: float
    text: str


class Transcript(BaseModel):
    """Full transcript of a source video."""

    language: str
    duration: float
    segments: list[Segment]
    words: list[Word]

    def save(self, path: Path) -> None:
        """Write the transcript to a JSON file."""
        path.write_text(self.model_dump_json(), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Transcript":
        """Read a transcript JSON file back into an object."""
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def words_between(self, start: float, end: float) -> list[Word]:
        """All words that start inside [start, end)."""
        return [w for w in self.words if start <= w.start < end]
