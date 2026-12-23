{
  pkgs,
  lib,
  uv2nix,
  pyproject-nix,
  pyproject-build-systems,
}:
let
  inherit (pkgs.callPackages pyproject-nix.build.util { }) mkApplication;

  python = pkgs.python3;

  workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ../.; };

  overlay = workspace.mkPyprojectOverlay {
    # Prefer prebuilt binary wheels as a package source.
    sourcePreference = "wheel";
  };

  pyproject-packages = pkgs.callPackage pyproject-nix.build.packages {
    inherit python;
  };

  pythonSet = pyproject-packages.overrideScope (
    lib.composeManyExtensions [
      pyproject-build-systems.overlays.default
      overlay
    ]
  );

  venv = (pythonSet.mkVirtualEnv "calendar-sync-env" workspace.deps.default).overrideAttrs (old: {
    passthru = lib.recursiveUpdate (old.passthru or { }) {
      inherit python;
    };
  });

  testVenv = (pythonSet.mkVirtualEnv "calendar-sync-test-env" workspace.deps.all).overrideAttrs (old: {
    passthru = lib.recursiveUpdate (old.passthru or { }) {
      inherit python;
    };
  });

  ruff = pythonSet.ruff.overrideAttrs (old: {
    meta = old.meta or { } // {
      mainProgram = "ruff";
    };
  });
in
{
  inherit
    venv
    testVenv
    python
    ruff
    ;

  calendar-sync = mkApplication {
    inherit venv;
    package = pythonSet.calendar-sync;
  };
}
