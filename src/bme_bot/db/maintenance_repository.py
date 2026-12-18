"""Bind the shared repository to the bot's configured equipment database."""
from studentsbme.infrastructure.maintenance import Maintenance
from .. import equipment_tree
from . import equipment_connection

_repo = Maintenance(equipment_connection.get_connection, equipment_tree.is_device)

get_sections = _repo.get_sections
get_section = _repo.get_section
create_section = _repo.create_section
rename_section = _repo.rename_section
delete_section = _repo.delete_section
setup_tables = _repo.setup_tables
get_enabled_state = _repo.get_enabled_state
is_enabled = _repo.is_enabled
set_enabled = _repo.set_enabled
get_item_counts = _repo.get_item_counts
get_populated_item_keys = _repo.get_populated_item_keys
has_any_content = _repo.has_any_content
get_items = _repo.get_items
get_items_with_ids = _repo.get_items_with_ids
get_item_snapshot = _repo.get_item_snapshot
update_item_text = _repo.update_item_text
update_item_media = _repo.update_item_media
delete_single_item = _repo.delete_single_item
get_item_clear_snapshot = _repo.get_item_clear_snapshot
add_item = _repo.add_item
clear_item = _repo.clear_item
