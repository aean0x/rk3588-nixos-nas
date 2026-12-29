# Shared nixpkgs overlays
{ inputs, ... }:
{
  flake.overlays.default = _final: prev: {
    stable = import inputs.nixpkgs-stable {
      system = prev.stdenv.hostPlatform.system;
      config.allowUnfree = true;
    };
    # Upstream bun cannot exec here (NixOS stub-ld). Take Bun 1.4 from
    # nixpkgs-bun so the hermes toolbox, which is ahead of ~/.bun/bin
    # on PATH, can start gbrain.
    bun =
      (import inputs.nixpkgs-bun {
        system = prev.stdenv.hostPlatform.system;
        config.allowUnfree = true;
      }).bun;
    # ncdu 2.x is Zig. zig 0.16 translate-c emits x86_64 objects and
    # links them as aarch64 ("incompatible with elf64-littleaarch64").
    # 1.x is C and cross-compiles.
    ncdu = prev.ncdu_1;
  };
}
