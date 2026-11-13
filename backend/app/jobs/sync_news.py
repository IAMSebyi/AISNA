import argparse
import asyncio
import json
import logging
from collections.abc import Sequence

from app.services.news_collector import get_news_collector

logger = logging.getLogger(__name__)


async def run_sync_job(
    *,
    symbols: Sequence[str] | None = None,
    limit: int | None = None,
) -> dict:
    """Execute one news collection + pruning cycle and return a JSON-serializable summary."""
    collector = get_news_collector()
    summary = await collector.run_cycle(batch_size=limit, symbols=symbols)
    return summary.to_dict()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one incremental AISNA news sync cycle.")
    parser.add_argument(
        "--symbols",
        nargs="*",
        default=None,
        help="Optional list of ticker symbols to sync immediately.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of symbols to process in this cycle.",
    )
    args = parser.parse_args(argv)

    result = asyncio.run(run_sync_job(symbols=args.symbols, limit=args.limit))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
