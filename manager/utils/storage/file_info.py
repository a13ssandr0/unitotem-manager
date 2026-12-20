from math import ceil
from os.path import isfile, join, basename, getsize
from typing import Optional

from pydantic import BaseModel, ConfigDict
from pymediainfo import MediaInfo

from utils.units import human_readable_size


def get_file_info(b, *f):
    dur = None
    dur_s = None
    mime = None
    if isfile(f := join(b, *f)):
        for track in MediaInfo.parse(f).general_tracks:  # type: ignore
            track_data = track.to_data()
            mime = track.internet_media_type
            if 'duration' in track_data:
                dur = track_data.get('other_duration', [None])[0]
                dur_s = ceil(int(track_data['duration']) / 1000)
            break  # we only need the first general track
    # MediaInfo does not classify PDFs, so the extension decides
    if f.lower().endswith('.pdf'):
        mime = 'application/pdf'
    return FileInfo(filename=basename(f), duration=dur, duration_s=dur_s,
                    size=human_readable_size(getsize(f)), mime=mime,
                    pages=pdf_pages(f) if mime == 'application/pdf' else None)


def pdf_pages(path) -> Optional[int]:
    """How many pages a PDF has, None if it cannot be read (encrypted, damaged): it then plays as one step."""
    try:
        from pypdf import PdfReader
        return len(PdfReader(path).pages)
    except Exception:
        return None


class FileInfo(BaseModel):
    model_config = ConfigDict(validate_assignment=True, frozen=True)
    filename: str
    duration: Optional[str] = None
    duration_s: Optional[int] = None
    size: str
    mime: Optional[str]
    pages: Optional[int] = None
