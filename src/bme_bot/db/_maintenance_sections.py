"""Compatibility exports for legacy maintenance section callers."""
from .maintenance_repository import (
    get_section as get_section,
    get_sections as get_sections,
    create_section as create_section,
    rename_section as rename_section,
    delete_section as delete_section,
)
