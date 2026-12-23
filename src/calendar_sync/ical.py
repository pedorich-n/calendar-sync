"""iCalendar feed fetching, identity, comparison and resource building."""

from __future__ import annotations

import hashlib
import re

import icalendar
import requests

from .config import Entry, Identity

DEFAULT_IGNORE_FIELDS = ("DTSTAMP", "SEQUENCE")
DEFAULT_IDENTITY_FIELDS = ("DTSTART", "DTEND", "SUMMARY")
SYNTHETIC_UID_DOMAIN = "calendar-sync"
SAFE_UID = re.compile(r"[A-Za-z0-9._@-]{1,80}")
USER_AGENT = "calendar-sync"
TZID_PROPERTIES = ("DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE", "RDATE")


def fetch(url: str, timeout: float) -> icalendar.Calendar:
    """Fetch and parse a feed. Errors never echo the URL, which may be secret."""
    last = ""
    for _ in range(2):
        try:
            response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
            return icalendar.Calendar.from_ical(response.content)
        except (requests.RequestException, ValueError) as error:
            detail = str(error).replace(url, "<source url>")
            last = f"{type(error).__name__}: {detail}"
    raise RuntimeError(f"source fetch failed: {last}")


def group_events(
    calendar: icalendar.Calendar,
) -> tuple[list[list[icalendar.Event]], int]:
    """VEVENTs grouped by UID, with cancelled and UID-less events separated."""
    groups: dict[str, list[icalendar.Event]] = {}
    anonymous: list[list[icalendar.Event]] = []
    cancelled = 0
    for component in calendar.walk("VEVENT"):
        if str(component.get("STATUS", "")).upper() == "CANCELLED":
            cancelled += 1
            continue
        uid = component.get("UID")
        if uid is None:
            anonymous.append([component])
            continue
        groups.setdefault(str(uid), []).append(component)
    return list(groups.values()) + anonymous, cancelled


def to_ical(value: object) -> bytes:
    render = getattr(value, "to_ical", None)
    if callable(render):
        rendered = render()
        return rendered if isinstance(rendered, bytes) else str(rendered).encode()
    return str(value).encode()


def property_key(value: object) -> bytes:
    parts = [to_ical(value)]
    params = getattr(value, "params", None) or {}
    for name in sorted(params):
        raw = params[name]
        items = raw if isinstance(raw, (list, tuple)) else [raw]
        parts.append(name.upper().encode() + b"=" + b",".join(to_ical(i) for i in items))
    return b"|".join(parts)


def values_of(component: icalendar.Component, name: str) -> list[object]:
    value = component.get(name)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def identity_key(entry: Entry, components: list[icalendar.Event]) -> str | None:
    if entry.identity is Identity.UID:
        uid = components[0].get("UID")
        return None if uid is None else str(uid)

    master = next(
        (item for item in components if item.get("RECURRENCE-ID") is None),
        components[0],
    )
    rendered: list[bytes] = []
    for name in entry.identity_fields:
        found = values_of(master, name)
        if not found:
            return None
        rendered.extend(sorted(property_key(value) for value in found))
    digest = hashlib.sha256(b"\x1f".join(rendered)).hexdigest()
    return f"{digest[:32]}@{SYNTHETIC_UID_DOMAIN}"


def canonical(component: icalendar.Component, ignore: frozenset[str]) -> tuple:
    """Order-insensitive view of a component, for change detection."""
    properties: list[tuple[str, bytes]] = []
    for name in sorted({key.upper() for key in component}):
        if name in ignore:
            continue
        for value in values_of(component, name):
            properties.append((name, property_key(value)))
    properties.sort()
    subcomponents = sorted(canonical(subcomponent, ignore) for subcomponent in component.subcomponents)
    return (component.name, tuple(properties), tuple(subcomponents))


def same_events(
    stored: list[icalendar.Event],
    source: list[icalendar.Event],
    ignore: frozenset[str],
) -> bool:
    if len(stored) != len(source):
        return False
    left = sorted(canonical(item, ignore) for item in stored)
    right = sorted(canonical(item, ignore) for item in source)
    return left == right


def timezones_for(components: list[icalendar.Event], timezones: list[icalendar.Component]) -> list[icalendar.Component]:
    """The feed's time zones that these components actually reference."""
    wanted: set[str] = set()
    for component in components:
        for name in TZID_PROPERTIES:
            for value in values_of(component, name):
                params = getattr(value, "params", None) or {}
                tzid = params.get("TZID")
                if tzid:
                    wanted.add(str(tzid))
    return [zone for zone in timezones if str(zone.get("TZID", "")) in wanted]


def build_resource(
    components: list[icalendar.Event],
    timezones: list[icalendar.Component],
    x_wr_timezone: object | None = None,
) -> bytes:
    calendar = icalendar.Calendar()
    calendar.add("PRODID", "-//pedorich-n//calendar-sync//EN")
    calendar.add("VERSION", "2.0")
    if x_wr_timezone is not None:
        # Floating times are only meaningful together with this hint.
        calendar.add("X-WR-TIMEZONE", str(x_wr_timezone))
    for timezone in timezones_for(components, timezones):
        calendar.add_component(timezone)
    for component in components:
        calendar.add_component(component)
    calendar.add_missing_timezones()
    return calendar.to_ical()


def href_for(uid: str) -> str:
    if SAFE_UID.fullmatch(uid):
        return f"{uid}.ics"
    return f"{hashlib.sha256(uid.encode()).hexdigest()[:40]}.ics"
