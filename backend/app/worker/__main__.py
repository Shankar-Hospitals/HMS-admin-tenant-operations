"""``python -m app.worker`` — run the HMS background worker."""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from app.core.secret_store import initialize_secret_store
from app.worker.runner import Worker


async def _serve(once: bool) -> int:
    worker = Worker()
    if once:
        await worker.run_cycle()
        await worker.suggester.drain()
        return 0
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await worker.run(stop)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker", description="HMS background worker")
    parser.add_argument("--once", action="store_true", help="run one cycle (jobs due + one outbox batch) and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    initialize_secret_store()
    return asyncio.run(_serve(args.once))


if __name__ == "__main__":
    sys.exit(main())
