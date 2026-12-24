{
  package,
}:
{
  config,
  lib,
  pkgs,
  utils,
  ...
}:
let
  inherit (utils.systemdUtils.unitOptions) unitOption;

  cfg = config.services.calendar-sync;

  tomlFormat = pkgs.formats.toml { };
  hasSettings = cfg.settings != { };

  renderedSettings = tomlFormat.generate "calendar-sync.toml" cfg.settings;

  configSource = if cfg.configFile != null then cfg.configFile else renderedSettings;
in
{
  options.services.calendar-sync = {
    enable = lib.mkEnableOption "calendar-sync";

    package = lib.mkOption {
      type = lib.types.package;
      default = package;
    };

    settings = lib.mkOption {
      type = tomlFormat.type;
      default = { };
      description = ''
        Inline configuration rendered to a TOML file and passed to the
        service. The attribute set follows the app's TOML schema (`caldav`,
        `sync`); an empty attribute set means no inline configuration.
        Values declared here end up in the Nix store, so use `configFile`
        for configurations containing secrets.
      '';
    };

    configFile = lib.mkOption {
      type = lib.types.nullOr lib.types.path;
      default = null;
      description = ''
        Path to an existing TOML configuration file. The file is exposed to
        the service through systemd credentials (`LoadCredential`), which
        makes it suitable for a sops-nix template containing secrets.
      '';
    };

    timerConfig = lib.mkOption {
      type = lib.types.nullOr (lib.types.attrsOf unitOption);
      default = null;
      description = ''
        When to run calendar-sync. See {manpage}`systemd.timer(5)` for
        details. If null no timer is created and the service only runs when
        explicitly started.
      '';
      example = {
        OnCalendar = "*-*-* 04,12,20:00:00";
        RandomizedDelaySec = "30m";
        Persistent = true;
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = hasSettings != (cfg.configFile != null);
        message = "services.calendar-sync: set exactly one of `settings` or `configFile`";
      }
    ];

    systemd.services.calendar-sync = {
      description = "Sync iCalendar feeds into CalDAV collections";

      restartTriggers = [ cfg.package ] ++ lib.optional hasSettings renderedSettings;

      serviceConfig = {
        Type = "oneshot";
        TimeoutStartSec = "15min";

        LoadCredential = [ "config:${configSource}" ];
        ExecStart = "${lib.getExe cfg.package} --config %d/config";

        # Hardening
        AmbientCapabilities = [ ];
        CapabilityBoundingSet = "";
        DynamicUser = true;
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateTmp = true;
        PrivateUsers = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        ProtectSystem = "strict";
        RemoveIPC = true;
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [
          "@system-service"
          "~@privileged"
        ];
      };
    };

    systemd.timers.calendar-sync = lib.mkIf (cfg.timerConfig != null) {
      description = "Timer for calendar-sync";
      wantedBy = [ "timers.target" ];
      timerConfig = cfg.timerConfig;
    };
  };
}
