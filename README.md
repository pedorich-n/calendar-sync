# calendar-sync

One-way, append-only synchronization from iCalendar (`.ics`) feeds into
CalDAV collections (designed against Radicale).

- **Append-only, never delete**: events that disappear from a feed stay in the
  target collection.
- **Update in place**: matching events are overwritten at their existing href
  instead of being duplicated.
- **Idempotent**: a run against unchanged sources writes nothing.
- **Config in TOML**: no environment variables; secrets live in the config
  file, which can be supplied through systemd credentials.

## Usage

```bash
uv sync
uv run calendar-sync --config config.toml
```

CLI options: `--config PATH` (required), `--only NAME` (repeatable),
`--dry-run`, `-v`/`--verbose`.

### Configuration

```toml
[caldav]
url = "https://radicale.example.com"
user = "service_calendar_sync"
password = "secret"

[[sync]]
name = "holidays-japan"
target = "f74b3d44-af0c-df44-39eb-a2e4dd0dded4"
url = "https://calendar.google.com/calendar/ical/en.japanese%23holiday%40group.v.calendar.google.com/public/basic.ics"

[[sync]]
name = "oncall"
target = "9079009b-b57d-4d38-934c-3ee187836c9c"
url = "https://app.incident.io/api/schedule_feeds/..."
identity = "content"
```

Per-entry options:

| Option            | Default                           | Meaning                                                                                                                    |
| ----------------- | --------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `identity`        | `"uid"`                           | `"uid"` matches by event UID; `"content"` matches by a hash of the identity fields and rewrites the stored UID accordingly |
| `identity_fields` | `["DTSTART", "DTEND", "SUMMARY"]` | Fields hashed in `content` mode                                                                                            |
| `ignore_fields`   | `["DTSTAMP", "SEQUENCE"]`         | Fields ignored when deciding whether an event changed                                                                      |
| `timeout`         | `60`                              | Feed fetch timeout in seconds                                                                                              |

Events with `STATUS:CANCELLED` are skipped. Recurrence overrides
(`RECURRENCE-ID`) are grouped with their master event into one resource.

## Nix package and NixOS module

```nix
{
  inputs.calendar-sync.url = "git+ssh://git@github.com/pedorich-n/calendar-sync?ref=refs/heads/main";

  # NixOS configuration:
  imports = [ inputs.calendar-sync.nixosModules.default ];

  services.calendar-sync = {
    enable = true;
    configFile = config.sops.templates."calendar-sync/config.toml".path;
    timerConfig = {
      OnCalendar = "*-*-* 04,12,20:00:00";
      RandomizedDelaySec = "30m";
      Persistent = true;
    };
  };
}
```

`services.calendar-sync` accepts exactly one of:

- `settings`: an attribute set in the app's TOML schema (e.g.
  `caldav = { url = ...; user = ...; password = ...; }; sync = [ ... ];`)
  rendered to a TOML file. An empty set `{}` means no inline settings. Values
  end up in the Nix store, so use this only for non-secret configurations.
- `configFile`: path to an existing TOML file, passed to the service via
  systemd `LoadCredential` (suitable for sops-nix templates containing
  secrets).

`timerConfig = null` (the default) creates no timer; the oneshot service then
only runs when started explicitly.
