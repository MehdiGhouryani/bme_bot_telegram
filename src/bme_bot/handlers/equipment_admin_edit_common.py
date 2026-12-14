# Shared state and guards for equipment admin editing.

AWAITING_NEW_PHOTO = "equipment_edit_awaiting_photo"
AWAITING_PHOTO_CONFIRMATION = "equipment_edit_awaiting_photo_confirmation"

DEFINITION_CAPTION_MAX_LENGTH = 1024
MAX_TELEGRAM_PHOTO_BYTES = 10 * 1024 * 1024


def is_foreign_edit_chat(edit_state: object, chat_id: int | None) -> bool:
    if not isinstance(edit_state, dict) or chat_id is None:
        return False
    expected_chat_id = edit_state.get("chat_id")
    return expected_chat_id is not None and expected_chat_id != chat_id
