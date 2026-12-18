"""Coalesce concurrent menu reads without retaining database results."""
import asyncio

from studentsbme.infrastructure.sqlite_equipment_repository import SQLiteEquipmentRepository


class WebCatalogRepository(SQLiteEquipmentRepository):
    def __init__(self, connection_factory, allowed_actions):
        super().__init__(connection_factory, allowed_actions)
        self._pending = {}
        self._search_slots = asyncio.Semaphore(4)

    async def find_existing_device_ids(self, device_ids, *, search=None):
        ids = tuple(device_ids)
        if search is not None:
            async with self._search_slots:
                return await super().find_existing_device_ids(ids, search=search)
        task = self._pending.get(ids)
        if task is None:
            task = asyncio.create_task(self._read(ids))
            self._pending[ids] = task
            task.add_done_callback(self._consume)
        # The caller filters the returned set in place.
        return (await asyncio.shield(task)).copy()

    async def _read(self, ids):
        try:
            return await super().find_existing_device_ids(ids)
        finally:
            self._pending.pop(ids, None)

    @staticmethod
    def _consume(task):
        # All waiting HTTP clients may have disconnected.
        if not task.cancelled():
            task.exception()
