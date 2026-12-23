from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import icalendar
import pytest
import requests

from calendar_sync.caldav import CalDavClient, Stored
from calendar_sync.cli import main
from calendar_sync.config import Entry
from calendar_sync.sync import sync_entry
from helpers import (
    FeedServerProtocol,
    RadicaleServerProtocol,
    calendar_bytes,
    event,
    make_entry,
    parse_events,
    report_resources,
)


def test_sync_creates_and_is_idempotent(client: CalDavClient, target: str, feed_server: FeedServerProtocol) -> None:
    feed_url = feed_server.set(
        "/feed.ics",
        calendar_bytes([event(uid="a", summary="A"), event(uid="b", summary="B")]),
    )
    entry = make_entry(target, feed_url)

    first = sync_entry(client, entry)
    assert (first.created, first.updated, first.unchanged, first.skipped, first.errors) == (
        2,
        0,
        0,
        0,
        [],
    )
    resources = report_resources(client, target)
    assert len(resources) == 2
    etags = {name: etag for name, (etag, _) in resources.items()}

    second = sync_entry(client, entry)
    assert (second.created, second.updated, second.unchanged) == (0, 0, 2)
    later = report_resources(client, target)
    assert {name: etag for name, (etag, _) in later.items()} == etags


def test_sync_updates_in_place_and_never_deletes(
    client: CalDavClient, target: str, feed_server: FeedServerProtocol
) -> None:
    feed_server.set(
        "/feed.ics",
        calendar_bytes([event(uid="a", summary="A"), event(uid="b", summary="B")]),
    )
    entry = make_entry(target, feed_server.url("/feed.ics"))
    sync_entry(client, entry)
    before = report_resources(client, target)
    assert set(before) == {"a.ics", "b.ics"}

    feed_server.set("/feed.ics", calendar_bytes([event(uid="a", summary="A changed")]))
    stats = sync_entry(client, entry)
    assert (stats.created, stats.updated, stats.unchanged) == (0, 1, 0)

    after = report_resources(client, target)
    assert set(after) == set(before)
    assert after["b.ics"][0] == before["b.ics"][0]
    assert [str(ev.get("SUMMARY")) for ev in parse_events(after["a.ics"][1])] == ["A changed"]
    assert len(parse_events(after["b.ics"][1])) == 1


def test_sync_content_identity_survives_uid_churn(
    client: CalDavClient, target: str, feed_server: FeedServerProtocol
) -> None:
    path = "/oncall.ics"
    feed_server.set(
        path,
        calendar_bytes([event(uid="uid-1", summary="On-call", start=date(2026, 2, 1), end=date(2026, 2, 2))]),
    )
    entry = make_entry(target, feed_server.url(path), name="oncall", identity="content")

    first = sync_entry(client, entry)
    assert (first.created, first.updated) == (1, 0)
    before = report_resources(client, target)
    assert len(before) == 1
    href = next(iter(before))
    synthetic_uid = str(parse_events(before[href][1])[0].get("UID"))
    assert synthetic_uid.endswith("@calendar-sync")

    feed_server.set(
        path,
        calendar_bytes([event(uid="uid-2", summary="On-call", start=date(2026, 2, 1), end=date(2026, 2, 2))]),
    )
    second = sync_entry(client, entry)
    assert (second.created, second.updated, second.unchanged) == (0, 0, 1)
    after = report_resources(client, target)
    assert list(after) == [href]
    assert after[href] == before[href]
    assert str(parse_events(after[href][1])[0].get("UID")) == synthetic_uid

    feed_server.set(
        path,
        calendar_bytes(
            [
                event(
                    uid="uid-3",
                    summary="On-call",
                    start=date(2026, 2, 1),
                    end=date(2026, 2, 2),
                    description="Updated details",
                )
            ]
        ),
    )
    third = sync_entry(client, entry)
    assert (third.created, third.updated, third.unchanged) == (0, 1, 0)
    after_update = report_resources(client, target)
    assert list(after_update) == [href]
    assert [str(ev.get("DESCRIPTION")) for ev in parse_events(after_update[href][1])] == ["Updated details"]

    feed_server.set(
        path,
        calendar_bytes([event(uid="uid-4", summary="Renamed", start=date(2026, 2, 1), end=date(2026, 2, 2))]),
    )
    fourth = sync_entry(client, entry)
    assert (fourth.created, fourth.updated, fourth.unchanged) == (1, 0, 0)
    assert len(report_resources(client, target)) == 2


def test_sync_groups_recurrence_skips_cancelled_and_hashes_unsafe_uid(
    client: CalDavClient, target: str, feed_server: FeedServerProtocol
) -> None:
    feed_server.set(
        "/mixed.ics",
        calendar_bytes(
            [
                event(uid="rec", summary="Weekly", rrule={"FREQ": "DAILY", "COUNT": "3"}),
                event(
                    uid="rec",
                    summary="Changed",
                    start=date(2026, 1, 2),
                    end=date(2026, 1, 3),
                    recurrence_id=date(2026, 1, 2),
                ),
                event(uid="cancel", summary="Gone", status="CANCELLED"),
                event(uid="bad:uid?*", summary="Unsafe"),
            ]
        ),
    )
    entry = make_entry(target, feed_server.url("/mixed.ics"))

    stats = sync_entry(client, entry)
    assert (stats.created, stats.updated, stats.unchanged, stats.skipped) == (2, 0, 0, 1)

    resources = report_resources(client, target)
    unsafe_href = hashlib.sha256(b"bad:uid?*").hexdigest()[:40] + ".ics"
    assert set(resources) == {"rec.ics", unsafe_href}
    recurrence_events = parse_events(resources["rec.ics"][1])
    assert len(recurrence_events) == 2
    assert {str(ev.get("SUMMARY")) for ev in recurrence_events} == {"Weekly", "Changed"}
    assert client.collection_state(client.collection_url(target), entry.name) == (True, True)


def test_sync_dry_run_makes_no_writes(client: CalDavClient, target: str, feed_server: FeedServerProtocol) -> None:
    feed_server.set("/feed.ics", calendar_bytes([event(uid="a", summary="A")]))
    entry = make_entry(target, feed_server.url("/feed.ics"))

    dry = sync_entry(client, entry, dry_run=True)
    assert (dry.created, dry.updated, dry.unchanged) == (1, 0, 0)
    assert report_resources(client, target) == {}
    assert client.collection_state(client.collection_url(target), entry.name) == (False, False)

    sync_entry(client, entry)
    before = report_resources(client, target)
    feed_server.set("/feed.ics", calendar_bytes([event(uid="a", summary="Changed")]))
    dry_update = sync_entry(client, entry, dry_run=True)
    assert (dry_update.created, dry_update.updated, dry_update.unchanged) == (0, 1, 0)
    assert report_resources(client, target) == before


def test_sync_isolates_item_write_errors(
    client: CalDavClient,
    target: str,
    feed_server: FeedServerProtocol,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed_server.set(
        "/feed.ics",
        calendar_bytes([event(uid="a", summary="A"), event(uid="b", summary="B")]),
    )
    entry = make_entry(target, feed_server.url("/feed.ics"))
    original = client.write_item

    def flaky(
        collection: str,
        entry_arg: Entry,
        key: str,
        components: list[icalendar.Event],
        timezones: list[icalendar.Component],
        stored: Stored | None,
        x_wr_timezone: object = None,
    ) -> tuple[str, str]:
        if key == "b":
            raise requests.ConnectionError("boom")
        return original(collection, entry_arg, key, components, timezones, stored, x_wr_timezone)

    monkeypatch.setattr(client, "write_item", flaky)
    stats = sync_entry(client, entry)

    assert stats.created == 1
    assert len(stats.errors) == 1
    assert "b" in stats.errors[0]
    assert set(report_resources(client, target)) == {"a.ics"}


def test_cli_syncs_from_toml_config(
    radicale_server: RadicaleServerProtocol,
    feed_server: FeedServerProtocol,
    target: str,
    tmp_path: Path,
) -> None:
    feed_url = feed_server.set("/feed.ics", calendar_bytes([event(uid="a", summary="A")]))
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f"[caldav]\n"
        f"url = {json.dumps(radicale_server.url)}\n"
        f"user = {json.dumps(radicale_server.user)}\n"
        f"password = {json.dumps(radicale_server.password)}\n"
        f"\n"
        f"[[sync]]\n"
        f'name = "smoke"\n'
        f"target = {json.dumps(target)}\n"
        f"url = {json.dumps(feed_url)}\n"
    )

    assert main(["--config", str(config_path)]) == 0

    session = requests.Session()
    session.auth = (radicale_server.user, radicale_server.password)
    client = CalDavClient(session, radicale_server.url, radicale_server.user)
    assert set(report_resources(client, target)) == {"a.ics"}
