from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from typing import Protocol

import icalendar

from calendar_sync.caldav import CALENDAR_DATA, ETAG, HREF, REPORT_BODY, XML_HEADERS, CalDavClient, first_text
from calendar_sync.config import Entry


class FeedServerProtocol(Protocol):
    def set(self, path: str, content: bytes | str) -> str: ...

    def url(self, path: str) -> str: ...


class RadicaleServerProtocol(Protocol):
    url: str
    user: str
    password: str


def event(
    uid: str | None = "event-1",
    *,
    summary: str = "Event",
    start: date = date(2026, 1, 1),
    end: date = date(2026, 1, 2),
    **properties: object,
) -> icalendar.Event:
    component = icalendar.Event()
    if uid is not None:
        component.add("UID", uid)
    component.add("DTSTART", start)
    component.add("DTEND", end)
    component.add("SUMMARY", summary)
    for name, value in properties.items():
        component.add(name.replace("_", "-").upper(), value)
    return component


def calendar_bytes(
    events: list[icalendar.Event],
    *,
    timezones: list[icalendar.Component] | None = None,
    x_wr_timezone: str | None = None,
) -> bytes:
    calendar = icalendar.Calendar()
    calendar.add("PRODID", "-//calendar-sync-test//EN")
    calendar.add("VERSION", "2.0")
    if x_wr_timezone is not None:
        calendar.add("X-WR-TIMEZONE", x_wr_timezone)
    for timezone in timezones or []:
        calendar.add_component(timezone)
    for component in events:
        calendar.add_component(component)
    return calendar.to_ical()


def make_entry(target: str, url: str, name: str = "test", **kwargs: object) -> Entry:
    return Entry(name=name, target=target, url=url, **kwargs)


def parse_events(data: str | bytes) -> list[icalendar.Event]:
    calendar = icalendar.Calendar.from_ical(data)
    return list(calendar.walk("VEVENT"))


def report_resources(client: CalDavClient, target: str) -> dict[str, tuple[str, str]]:
    response = client.session.request(
        "REPORT",
        client.collection_url(target),
        data=REPORT_BODY,
        headers={**XML_HEADERS, "Depth": "1"},
        timeout=60,
    )
    if response.status_code == 404:
        return {}
    response.raise_for_status()
    resources: dict[str, tuple[str, str]] = {}
    for element in ET.fromstring(response.content).iter("{DAV:}response"):
        href = first_text(element, HREF)
        data = first_text(element, CALENDAR_DATA)
        if href and data:
            resources[href.rsplit("/", 1)[-1]] = ((first_text(element, ETAG) or "").strip(), data)
    return resources
