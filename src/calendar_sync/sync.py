"""Synchronization orchestration."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import icalendar
import requests

from .caldav import CalDavClient
from .config import Entry, Identity
from .ical import fetch, group_events, identity_key, same_events

logger = logging.getLogger(__name__)


@dataclass
class Stats:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)

    def describe(self) -> str:
        parts = [
            f"{self.created} created",
            f"{self.updated} updated",
            f"{self.unchanged} unchanged",
        ]
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        if self.errors:
            parts.append(f"{len(self.errors)} failed")
        return ", ".join(parts)


def sync_entry(
    client: CalDavClient,
    entry: Entry,
    dry_run: bool = False,
) -> Stats:
    stats = Stats()
    collection = client.collection_url(entry.target)

    calendar = fetch(entry.url.get_secret_value(), entry.timeout)
    timezones = list(calendar.walk("VTIMEZONE"))
    x_wr_timezone = calendar.get("X-WR-TIMEZONE")
    groups, cancelled = group_events(calendar)
    stats.skipped += cancelled
    if not groups:
        logger.info(f"{entry.name}: feed has no events, nothing to do")
        return stats

    wanted: dict[str, list[icalendar.Event]] = {}
    for components in groups:
        key = identity_key(entry, components)
        if key is None:
            stats.skipped += 1
            logger.warning(f"skipping event without {entry.identity} identity")
            continue
        if key in wanted:
            stats.skipped += 1
            logger.warning(f"duplicate event {key} in feed, keeping the first")
            continue
        if entry.identity is Identity.CONTENT:
            for component in components:
                component.pop("UID", None)
                component.add("UID", key)
        wanted[key] = components

    exists, properties_current = client.collection_state(collection, entry.name)
    if not exists and not dry_run:
        client.create_collection(collection, entry.name)
    stored = client.list_target(collection, entry) if exists else {}

    ignore = frozenset(entry.ignore_fields)
    for key, components in wanted.items():
        item = stored.get(key)
        if item is not None and same_events(item.components, components, ignore):
            stats.unchanged += 1
            logger.debug(f"unchanged {key}")
            continue
        action = "update" if item is not None else "create"
        if dry_run:
            logger.info(f"would {action} {key}")
            if action == "create":
                stats.created += 1
            else:
                stats.updated += 1
            continue
        try:
            done, name = client.write_item(
                collection,
                entry,
                key,
                components,
                timezones,
                item,
                x_wr_timezone,
            )
        except requests.RequestException as error:
            stats.errors.append(f"{key}: {error}")
            logger.error(f"{key}: {error}")
            continue
        if done == "created":
            stats.created += 1
        else:
            stats.updated += 1
        logger.debug(f"{done} {name}")

    if not dry_run and not properties_current and not stats.errors:
        client.apply_properties(collection, entry.name)
    return stats
