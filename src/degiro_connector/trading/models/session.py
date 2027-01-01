from dataclasses import dataclass, field


def _is_valid_session_id(value: str) -> bool:
    if not value:
        return False
    return not any(
        ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch == ";" for ch in value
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
                "session_id must be a non-empty string without whitespace, "
                "control characters, or ';'."
            )
        if self.int_account is not None and (
            isinstance(self.int_account, bool)
            or not isinstance(self.int_account, int)
            or self.int_account <= 0
        ):
            raise ValueError("int_account must be a positive integer or None.")
