"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path

import requests

from .caldav import CalDavClient
from .config import ConfigError, load_config
from .sync import Stats, sync_entry

logger = logging.getLogger(__name__)


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="[%(levelname)s] %(message)s",
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="One-way, append-only sync from iCalendar feeds into CalDAV collections."
    )
    parser.add_argument(
        "--config",
        required=True,
        help="TOML configuration file",
    )
    parser.add_argument("--only", action="append", default=[], help="sync only this entry (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="report actions without writing")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every event")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(args.verbose)
    try:
        config = load_config(Path(args.config))
    except ConfigError as error:
        logger.error(f"{error}")
        return 1

    entries = list(config.sync)
    if args.only:
        unknown = sorted(set(args.only) - {entry.name for entry in entries})
        if unknown:
            logger.error(f"unknown sync entries: {', '.join(unknown)}")
            return 1
        entries = [entry for entry in entries if entry.name in args.only]

    session = requests.Session()
    session.auth = (config.caldav.user, config.caldav.password.get_secret_value())
    client = CalDavClient(session, str(config.caldav.url), config.caldav.user)

    failed = 0
    totals = Stats()
    for entry in entries:
        try:
            stats = sync_entry(client, entry, args.dry_run)
        except (requests.RequestException, RuntimeError, ET.ParseError) as error:
            logger.error(f"{entry.name}: error: {error}")
            failed += 1
            continue
        prefix = "would sync" if args.dry_run else "synced"
        logger.info(f"{entry.name}: {prefix} ({stats.describe()})")
        totals.created += stats.created
        totals.updated += stats.updated
        totals.unchanged += stats.unchanged
        totals.skipped += stats.skipped
        failed += len(stats.errors)

    logger.info(f"total: {totals.describe()}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
