import asyncio
from collections.abc import Callable


async def wait_until(predicate: Callable[[], bool], timeout_s: float = 5.0) -> None:
    """Real-time wait for something a file descriptor or child process does."""
    async with asyncio.timeout(timeout_s):
        while not predicate():
            await asyncio.sleep(0.005)
