"""Cancel provider work when the ASGI client disconnects after body parsing."""

import asyncio

from fastapi import Request

from studentsbme.application.ai_assistant import AIAnswer, AIRequest


class ClientDisconnected(asyncio.CancelledError):
    pass


async def _disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def ask_until_disconnect(
    request: Request, reservation: AIRequest, conversation: str, prompt: str,
) -> AIAnswer:
    async with reservation:
        if await request.is_disconnected():
            raise ClientDisconnected
        watcher = asyncio.create_task(_disconnect(request))
        work = asyncio.create_task(reservation.ask(conversation, prompt))
        try:
            done, _ = await asyncio.wait((work, watcher), return_when=asyncio.FIRST_COMPLETED)
            if work in done:
                return work.result()
            watcher.result()
            raise ClientDisconnected
        finally:
            for task in (watcher, work):
                if not task.done():
                    task.cancel()
            await asyncio.gather(watcher, work, return_exceptions=True)
