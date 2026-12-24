{
  inputs,
  ...
}:
{
  perSystem =
    { pkgs, ... }:
    let
      uv-workspace = import ../nix/uv-workspace.nix {
        inherit pkgs;
        inherit (pkgs) lib;
        inherit (inputs) uv2nix pyproject-nix pyproject-build-systems;
      };
    in
    {
      packages = {
        inherit (uv-workspace) venv calendar-sync ruff;
      };
    };
}
