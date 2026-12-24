{
  inputs,
  ...
}:
{
  perSystem =
    {
      pkgs,
      ...
    }:
    let
      uv-workspace = import ../nix/uv-workspace.nix {
        inherit pkgs;
        inherit (pkgs) lib;
        inherit (inputs) uv2nix pyproject-nix pyproject-build-systems;
      };
    in
    {
      checks.calendar-sync-tests = pkgs.stdenv.mkDerivation {
        name = "calendar-sync-tests";
        src = ../.;

        nativeBuildInputs = [
          uv-workspace.testVenv
          pkgs.radicale
        ];

        buildPhase = ''
          runHook preBuild
          pytest -q tests
          runHook postBuild
        '';

        installPhase = "touch $out";
      };
    };
}
