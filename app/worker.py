"""Standalone worker process (`python -m app.worker`) for the Redis queue backend."""

from __future__ import annotations

import asyncio
import os
import signal
import socket
from contextlib import suppress

from app.config import get_settings
from app.container import build_container
from app.jobs import run_worker
from app.observability import configure_logging


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.env)
    container = build_container(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):  # not available on Windows
            loop.add_signal_handler(sig, stop.set)
    try:
        await run_worker(container.jobs, container.queue, stop, f"{socket.gethostname()}-{os.getpid()}")
    finally:
        await container.close()


if __name__ == "__main__":
    asyncio.run(main())
