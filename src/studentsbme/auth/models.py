# src/studentsbme/auth/models.py

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WebSessionRecord:
    user_id: int
    expires_at: int


__all__ = ["WebSessionRecord"]
