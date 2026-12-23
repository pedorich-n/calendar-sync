from __future__ import annotations

import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import icalendar
import pytest

from calendar_sync.config import Entry, Identity
from calendar_sync.ical import (
    build_resource,
    fetch,
    group_events,
    href_for,
    identity_key,
    same_events,
    timezones_for,
)
from helpers import FeedServerProtocol, calendar_bytes, event


def _entry(**kwargs: object) -> Entry:
    return Entry(name="test", target="target", url="https://example.com/feed.ics", **kwargs)


def test_identity_uid_and_content() -> None:
    assert identity_key(_entry(), [event(uid="abc")]) == "abc"
    assert identity_key(_entry(), [event(uid=None)]) is None

    content_entry = _entry(identity=Identity.CONTENT)
    first = identity_key(content_entry, [event(uid="one", summary="Shift")])
    second = identity_key(content_entry, [event(uid="two", summary="Shift")])
    assert first is not None and first == second
    assert first.endswith("@calendar-sync")
    assert identity_key(content_entry, [event(uid="one", summary="Other")]) != first


def test_canonical_comparison_ignores_order_and_ignored_fields() -> None:
    left = event(uid="a", summary="Event")
    right = icalendar.Event()
    right.add("SUMMARY", "Event")
    right.add("SEQUENCE", "3")
    right.add("DTSTAMP", datetime(2026, 1, 1, tzinfo=ZoneInfo("UTC")))
    right.add("DTEND", date(2026, 1, 2))
    right.add("DTSTART", date(2026, 1, 1))
    right.add("UID", "a")

    ignore = frozenset(("DTSTAMP", "SEQUENCE"))
    assert same_events([left], [right], ignore)
    assert not same_events([left], [event(uid="a", summary="Changed")], ignore)


def test_group_events_groups_recurrences_and_skips_cancelled() -> None:
    master = event(
        uid="rec",
        summary="Weekly",
        rrule={"FREQ": "DAILY", "COUNT": "3"},
    )
    override = event(
        uid="rec",
        summary="Changed",
        start=date(2026, 1, 2),
        end=date(2026, 1, 3),
        recurrence_id=date(2026, 1, 2),
    )
    cancelled = event(uid="cancel", status="CANCELLED")
    anonymous = event(uid=None)

    calendar = icalendar.Calendar.from_ical(calendar_bytes([master, override, cancelled, anonymous]))
    groups, cancelled_count = group_events(calendar)

    assert cancelled_count == 1
    assert sorted(len(group) for group in groups) == [1, 2]


def test_href_for_safe_and_unsafe_uids() -> None:
    assert href_for("20260101_abc@google.com") == "20260101_abc@google.com.ics"

    unsafe = "bad:uid?*"
    hashed = href_for(unsafe)
    assert hashed == hashlib.sha256(unsafe.encode()).hexdigest()[:40] + ".ics"
    assert all(char not in hashed for char in ":?*,$'\"`")


def test_timezones_for_and_build_resource() -> None:
    kyiv = ZoneInfo("Europe/Kyiv")
    tz_kyiv = icalendar.Timezone.from_tzinfo(kyiv, first_date=date(2026, 1, 1), last_date=date(2026, 1, 2))
    tz_tokyo = icalendar.Timezone.from_tzinfo(
        ZoneInfo("Asia/Tokyo"), first_date=date(2026, 1, 1), last_date=date(2026, 1, 2)
    )

    component = icalendar.Event()
    component.add("UID", "tz")
    component.add("SUMMARY", "TZ")
    component.add("DTSTART", datetime(2026, 1, 1, 9, 0, tzinfo=kyiv))
    component.add("DTEND", datetime(2026, 1, 1, 10, 0, tzinfo=kyiv))

    assert timezones_for([component], [tz_kyiv, tz_tokyo]) == [tz_kyiv]
    resource = build_resource([component], [tz_kyiv, tz_tokyo], "UTC")
    parsed = icalendar.Calendar.from_ical(resource)
    assert str(parsed.get("X-WR-TIMEZONE")) == "UTC"
    assert {str(zone.get("TZID")) for zone in parsed.walk("VTIMEZONE")} == {"Europe/Kyiv"}


def test_fetch_error_redacts_secret_url(feed_server: FeedServerProtocol) -> None:
    url = feed_server.url("/missing-SECRET-TOKEN")
    with pytest.raises(RuntimeError) as excinfo:
        fetch(url, 5)
    message = str(excinfo.value)
    assert "SECRET-TOKEN" not in message
    assert "<source url>" in message
