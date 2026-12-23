"""Minimal CalDAV client for Radicale-compatible collections and items."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape

import icalendar
import requests

from .config import Entry
from .ical import build_resource, href_for, identity_key

logger = logging.getLogger(__name__)

DAV = "DAV:"
CALDAV = "urn:ietf:params:xml:ns:caldav"
HREF = f"{{{DAV}}}href"
ETAG = f"{{{DAV}}}getetag"
DISPLAY_NAME = f"{{{DAV}}}displayname"
CALENDAR_DATA = f"{{{CALDAV}}}calendar-data"
COMPONENT = f"{{{CALDAV}}}comp"

XML_HEADERS = {"Content-Type": 'text/xml; charset="utf-8"'}
ICS_HEADERS = {"Content-Type": "text/calendar; charset=utf-8"}

PROPFIND_BODY = f"""<?xml version="1.0" encoding="utf-8"?>
<D:propfind xmlns:D="{DAV}" xmlns:C="{CALDAV}">
  <D:prop>
    <D:displayname/>
    <C:supported-calendar-component-set/>
  </D:prop>
</D:propfind>"""

REPORT_BODY = f"""<?xml version="1.0" encoding="utf-8"?>
<C:calendar-query xmlns:D="{DAV}" xmlns:C="{CALDAV}">
  <D:prop>
    <D:getetag/>
    <C:calendar-data/>
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR">
      <C:comp-filter name="VEVENT"/>
    </C:comp-filter>
  </C:filter>
</C:calendar-query>"""


@dataclass
class Stored:
    name: str
    etag: str
    components: list[icalendar.Event]


def first_text(element: ET.Element, tag: str) -> str | None:
    found = next(element.iter(tag), None)
    return None if found is None else found.text


def property_body(name: str, wrapper: str) -> bytes:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<{wrapper} xmlns:D="{DAV}" xmlns:C="{CALDAV}">
  <D:set>
    <D:prop>
      <D:displayname>{escape(name)}</D:displayname>
      <C:supported-calendar-component-set>
        <C:comp name="VEVENT"/>
      </C:supported-calendar-component-set>
    </D:prop>
  </D:set>
</{wrapper}>""".encode()


class CalDavClient:
    def __init__(self, session: requests.Session, base_url: str, user: str) -> None:
        self.session = session
        self.base_url = base_url.rstrip("/")
        self.user = user

    def collection_url(self, target: str) -> str:
        return f"{self.base_url}/{self.user}/{target}/"

    def collection_state(self, url: str, name: str) -> tuple[bool, bool]:
        """Whether the collection exists, and whether its properties are current."""
        response = self.session.request(
            "PROPFIND",
            url,
            data=PROPFIND_BODY,
            headers={**XML_HEADERS, "Depth": "0"},
            timeout=60,
        )
        if response.status_code == 404:
            return False, False
        response.raise_for_status()
        root = ET.fromstring(response.content)
        display = first_text(root, DISPLAY_NAME)
        components = {item.get("name", "") for item in root.iter(COMPONENT)}
        return True, display == name and "VEVENT" in components

    def create_collection(self, url: str, name: str) -> None:
        response = self.session.request(
            "MKCALENDAR",
            url,
            data=property_body(name, "C:mkcalendar"),
            headers=XML_HEADERS,
            timeout=60,
        )
        if response.status_code in (403, 405, 501):
            # The first item write creates the collection on servers that refuse
            # MKCALENDAR here; the properties are patched afterwards.
            logger.info(f"MKCALENDAR refused ({response.status_code}), creating by write")
            return
        response.raise_for_status()

    def apply_properties(self, url: str, name: str) -> None:
        response = self.session.request(
            "PROPPATCH",
            url,
            data=property_body(name, "D:propertyupdate"),
            headers=XML_HEADERS,
            timeout=60,
        )
        if response.status_code >= 400:
            logger.warning(f"could not set collection properties: {response.status_code}")

    def list_target(self, url: str, entry: Entry) -> dict[str, Stored]:
        response = self.session.request(
            "REPORT",
            url,
            data=REPORT_BODY,
            headers={**XML_HEADERS, "Depth": "1"},
            timeout=120,
        )
        response.raise_for_status()

        items: list[Stored] = []
        for element in ET.fromstring(response.content).iter(f"{{{DAV}}}response"):
            href = first_text(element, HREF)
            data = first_text(element, CALENDAR_DATA)
            if not href or not data:
                continue
            try:
                calendar = icalendar.Calendar.from_ical(data)
            except ValueError:
                logger.warning(f"unparsable stored item {href}")
                continue
            components = list(calendar.walk("VEVENT"))
            if not components:
                continue
            items.append(
                Stored(
                    name=href.rsplit("/", 1)[-1],
                    etag=(first_text(element, ETAG) or "").strip(),
                    components=components,
                )
            )

        stored: dict[str, Stored] = {}
        for item in sorted(items, key=lambda item: item.name):
            key = identity_key(entry, item.components)
            if key is None:
                continue
            if key in stored:
                logger.warning(f"duplicate stored event for {key}, keeping {stored[key].name}")
                continue
            stored[key] = item
        return stored

    def put(self, url: str, body: bytes, precondition: dict[str, str]) -> requests.Response:
        return self.session.put(url, data=body, headers={**ICS_HEADERS, **precondition}, timeout=120)

    def current_etag(self, url: str) -> str | None:
        response = self.session.get(url, timeout=60)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.headers.get("ETag")

    def write_item(
        self,
        collection: str,
        entry: Entry,
        key: str,
        components: list[icalendar.Event],
        timezones: list[icalendar.Component],
        stored: Stored | None,
        x_wr_timezone: object | None = None,
    ) -> tuple[str, str]:
        body = build_resource(components, timezones, x_wr_timezone)

        if stored is None:
            name = href_for(key)
            response = self.put(collection + name, body, {"If-None-Match": "*"})
            if response.status_code in (409, 412):
                refreshed = self.list_target(collection, entry).get(key)
                if refreshed is None:
                    response.raise_for_status()
                return self.write_item(
                    collection,
                    entry,
                    key,
                    components,
                    timezones,
                    refreshed,
                    x_wr_timezone,
                )
            response.raise_for_status()
            return "created", name

        url = collection + stored.name
        response = self.put(url, body, {"If-Match": stored.etag})
        if response.status_code == 412:
            etag = self.current_etag(url)
            if etag is None:
                response.raise_for_status()
            response = self.put(url, body, {"If-Match": etag})
        response.raise_for_status()
        return "updated", stored.name
