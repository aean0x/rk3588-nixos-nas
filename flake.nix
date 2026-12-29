{
  description = "NixOS configuration for ROCK 5 ITX";

  # Garnix hosted cache shut down 2026-07-15 — do not re-add cache.garnix.io.
  # Default cache.nixos.org is enough; optional private caches via Cachix/Attic.

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    nixpkgs-stable.url = "github:NixOS/nixpkgs/nixos-25.11";
    flake-parts = {
      url = "github:hercules-ci/flake-parts";
      inputs.nixpkgs-lib.follows = "nixpkgs";
    };
    # gbrain 0.60 refuses Bun < 1.4. The locked nixpkgs bun is 1.3.13.
    nixpkgs-bun.url = "github:NixOS/nixpkgs/02c087f3fe673c9e317f206a627cb6b910336dbe";
    # aarch64 pumpkin. The root pin's drv crashes rustc in pumpkin-data
    # (Hydra 350395205, same failure under qemu). This rev has a cached
    # aarch64 binary of the same version. Do not float it.
    nixpkgs-pumpkin.url = "github:NixOS/nixpkgs/fe13242281a67641c0102cdb1087f0ebe586c7df";
    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # Hermes Agent (NousResearch). Pin a release tag, never main: upstream
    # main carries version = "0.0.0" (the real version is set at release), so
    # a main-tracking build reports 0.0.0 and every plugin behind a
    # `requires_hermes` floor silently drops out of the tool surface. Main
    # also moves the sealed venv's dependency set under us. Bump the tag
    # deliberately.
    hermes-agent.url = "github:NousResearch/hermes-agent";
    hermes-webui.url = "github:nesquena/hermes-webui";
    # Media stack: Sonarr/Radarr (+ optional others) with declarative settings-sync
    nixarr.url = "github:nix-media-server/nixarr";
    hermes-pnp = {
      url = "github:aean0x/hermes-pnp";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.hermes-agent.follows = "hermes-agent";
      inputs.hermes-webui.follows = "hermes-webui";
    };
  };

  outputs =
    inputs@{ flake-parts, ... }:
    flake-parts.lib.mkFlake { inherit inputs; } {
      imports = [ ./flake ];
    };
}
