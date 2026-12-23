from __future__ import annotations

import pytest
import requests

from calendar_sync.caldav import CalDavClient, Stored
from calendar_sync.config import Entry
from helpers import event


class FakeResponse:
    def __init__(self, status_code: int = 204) -> None:
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


def _client() -> CalDavClient:
    return CalDavClient(requests.Session(), "http://example.invalid", "test-user")


def _entry() -> Entry:
    return Entry(name="test", target="target", url="https://example.com/feed.ics")


def test_write_item_retries_stale_etag(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client()
    collection = client.collection_url("target")
    calls: list[tuple[str, dict[str, str]]] = []
    responses = [FakeResponse(412), FakeResponse(204)]

    def fake_put(url: str, body: bytes, precondition: dict[str, str]) -> FakeResponse:
        calls.append((url, precondition.copy()))
        return responses.pop(0)

    monkeypatch.setattr(client, "put", fake_put)
    monkeypatch.setattr(client, "current_etag", lambda url: '"fresh"')

    stored = Stored(
        name="event.ics",
        etag='"stale"',
        components=[event(uid="event", summary="Old")],
    )
    result = client.write_item(
        collection,
        _entry(),
        "event",
        [event(uid="event", summary="New")],
        [],
        stored,
    )

    assert result == ("updated", "event.ics")
    assert calls == [
        (collection + "event.ics", {"If-Match": '"stale"'}),
        (collection + "event.ics", {"If-Match": '"fresh"'}),
    ]


@pytest.mark.parametrize("conflict_status", [409, 412])
def test_write_item_falls_back_to_update_on_create_conflict(
    monkeypatch: pytest.MonkeyPatch, conflict_status: int
) -> None:
    client = _client()
    collection = client.collection_url("target")
    calls: list[tuple[str, dict[str, str]]] = []
    responses = [FakeResponse(conflict_status), FakeResponse(204)]

    def fake_put(url: str, body: bytes, precondition: dict[str, str]) -> FakeResponse:
        calls.append((url, precondition.copy()))
        return responses.pop(0)

    existing = Stored(
        name="existing.ics",
        etag='"e1"',
        components=[event(uid="event", summary="Old")],
    )
    monkeypatch.setattr(client, "put", fake_put)
    monkeypatch.setattr(client, "list_target", lambda url, entry: {"event": existing})

    result = client.write_item(
        collection,
        _entry(),
        "event",
        [event(uid="event", summary="New")],
        [],
        None,
    )

    assert result == ("updated", "existing.ics")
    assert [url for url, _ in calls] == [
        collection + "event.ics",
        collection + "existing.ics",
    ]
    assert calls[0][1] == {"If-None-Match": "*"}
    assert calls[1][1] == {"If-Match": '"e1"'}
