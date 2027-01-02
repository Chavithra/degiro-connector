from dataclasses import dataclass, field

# Delimiters of a URL or of a ``Cookie`` header (RFC 6265).
_FORBIDDEN_SESSION_ID_CHARS = frozenset('";\\,#/?&%')


def _is_valid_session_id(value: str) -> bool:
    return bool(value) and all(
        33 <= ord(ch) <= 126 and ch not in _FORBIDDEN_SESSION_ID_CHARS for ch in value
    )


@dataclass(frozen=True)
class TradingSession:
    """Pure in-memory session value object (zero network I/O)."""

    session_id: str = field(repr=False)
    int_account: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not _is_valid_session_id(
            self.session_id
        ):
            raise ValueError(
                "session_id must be a non-empty string of printable ASCII without "
                'whitespace or any of: " ; \\ , # / ? & %'
            )
        if self.int_account is not None and (
            isinstance(self.int_account, bool)
            or not isinstance(self.int_account, int)
            or self.int_account <= 0
        ):
            raise ValueError("int_account must be a positive integer or None.")
