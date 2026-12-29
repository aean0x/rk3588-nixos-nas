# Top-level flake-parts module
let
  settings = import ../settings.nix;
  # Workstation vs on-device. Used so the live system can stay qemu-native
  # aarch64 for userspace while the kernel still comes from pkgsCross.
  evalHost = builtins.currentSystem or settings.hostSystem;
in
{
  systems = [
    "x86_64-linux"
    "aarch64-linux"
  ];

  _module.args = {
    inherit settings evalHost;
  };

  imports = [
    ./overlays.nix
    ./hosts.nix
    ./packages.nix
    ./devshell.nix
  ];
}
