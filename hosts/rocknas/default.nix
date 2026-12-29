# Host configuration for rocknas (ROCK5 ITX)
{
  config,
  ...
}:

{
  imports = [
    ../../modules/core/packages.nix
    ./partitions.nix
    ./services.nix
    ../../modules/services/attic.nix
    ./containers.nix
    ../../modules/core/tasks.nix
    ../../modules/core/base.nix
    ../../users/admin
  ];

  # Enable Bluetooth (required for Matter commissioning)
  hardware.bluetooth.enable = true;
  hardware.bluetooth.powerOnBoot = true;

  # ===================
  # Boot configuration (Rock5 ITX specific)
  # ===================
  boot.loader = {
    systemd-boot = {
      enable = true;
      extraFiles.${config.hardware.deviceTree.name} =
        "${config.hardware.deviceTree.package}/${config.hardware.deviceTree.name}";
      extraInstallCommands = ''
        mkdir -p /boot/dtb/base
        cp -r ${config.hardware.deviceTree.package}/rockchip/* /boot/dtb/base/
        sync
      '';
    };
    efi = {
      canTouchEfiVariables = true;
      efiSysMountPoint = "/boot/efi";
    };
    timeout = 3;
  };

  # ===================
  # Host binary cache
  # ===================
  nix.settings = {
    # cache.nixos.org is appended by the NixOS nix module; do not repeat it.
    # Pull local derivations (patched omp, CUDA llama-cpp) from loopback Attic.
    substituters = [ "http://127.0.0.1:8080/rocknas" ];
    trusted-public-keys = [
      "rocknas:LWLWLwtHBoupdv5fLLDYxtsFlw2C3M+C8+iJRwq+GJE="
    ];
  };
}
