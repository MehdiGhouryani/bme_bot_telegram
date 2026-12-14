# src/studentsbme/application/admin_policy.py
#
# Pure role checks shared by bot and web adapters. Identity lookup and storage
# remain adapter responsibilities; this module only applies the policy.

from collections.abc import Iterable


def is_admin_user(
    user_id: int | str,
    static_admin_ids: Iterable[int | str],
    dynamic_admin_ids: Iterable[int | str],
) -> bool:
    """Return whether an identity belongs to either configured admin set."""
    target = str(user_id)
    # The bot adapter keeps static IDs as a sequence of strings and dynamic
    # IDs as a set of strings. Preserve O(1) lookup for the dynamic cache.
    return target in static_admin_ids or target in dynamic_admin_ids


def is_main_admin_user(user_id: int | str, main_admin_id: int | str | None) -> bool:
    """Only the configured primary administrator may manage admin membership."""
    return main_admin_id is not None and str(user_id) == str(main_admin_id)


def combine_admin_ids(
    static_admin_ids: Iterable[int | str],
    dynamic_admin_ids: Iterable[int | str],
) -> list[str]:
    """Merge static and dynamic IDs without duplicates, preserving source order."""
    return list(dict.fromkeys([
        *(str(item) for item in static_admin_ids),
        *(str(item) for item in dynamic_admin_ids),
    ]))


__all__ = ["combine_admin_ids", "is_admin_user", "is_main_admin_user"]
