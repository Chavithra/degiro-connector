from dataclasses import dataclass
from mimetypes import guess_extension

_KNOWN_IMAGE_EXTENSIONS: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/svg+xml": ".svg",
    "image/gif": ".gif",
}


@dataclass(frozen=True)
class CompanyLogo:
    """Original image bytes and the media type reported by DEGIRO."""

    content: bytes
    content_type: str

    @property
    def extension(self) -> str:
        """File extension for the media type, or .bin when it is unknown."""
        media_type = self.content_type.split(";", 1)[0].strip().lower()
        return (
            _KNOWN_IMAGE_EXTENSIONS.get(media_type)
            or guess_extension(media_type, strict=False)
            or ".bin"
        )
