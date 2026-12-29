# NixOS host configurations, installer images, and exported shared modules
{
  config,
  inputs,
  settings,
  evalHost,
  ...
}:
let
  inherit (inputs) nixpkgs sops-nix nixarr;

  # Build a full NixOS host from hosts/<name>/
  mkHost =
    {
      hostDir,
      hostSettings ? settings,
      system ? hostSettings.targetSystem,
      includeSops ? true,
      includeDeviceScripts ? true,
      extraModules ? [ ],
    }:
    nixpkgs.lib.nixosSystem {
      inherit system;
      specialArgs = {
        inherit inputs evalHost;
        settings = hostSettings;
      };
      modules =
        [
          {
            nixpkgs.overlays = [ config.flake.overlays.default ];
            # Userspace is native aarch64 (qemu-user/binfmt on the workstation).
            # PR #86 set crossSystem here and broke gh/haskell/dotnet/zig/bun.
            # Kernel is still CROSS_COMPILE via pkgsCross in hardware-configuration.nix.
          }
        ]
        ++ nixpkgs.lib.optional includeSops sops-nix.nixosModules.sops
        ++ [
          nixarr.nixosModules.default
          (hostDir + "/hardware-configuration.nix")
          hostDir
        ]
        ++ nixpkgs.lib.optional includeSops ../secrets/sops.nix
        ++ nixpkgs.lib.optional includeDeviceScripts ../modules/core/device-scripts.nix
        ++ extraModules;
    };

  # Build cross-compiled USB ISO and PXE netboot installer configurations for a host
  mkInstallers =
    {
      hostDir,
      hostSettings ? settings,
    }:
    let
      installerModules = [
        (hostDir + "/hardware-configuration.nix")
        ../modules/core/installer.nix
        {
          nixpkgs.crossSystem.system = hostSettings.targetSystem;
          nixpkgs.localSystem.system = hostSettings.hostSystem;
        }
      ];
    in
    {
      "${hostSettings.hostName}-ISO" = nixpkgs.lib.nixosSystem {
        system = hostSettings.targetSystem;
        specialArgs = {
          inherit inputs evalHost;
          settings = hostSettings;
        };
        modules =
          [
            "${nixpkgs}/nixos/modules/installer/cd-dvd/installation-cd-minimal.nix"
            (
              { config, ... }:
              {
                isoImage = {
                  volumeID = builtins.substring 0 32 "${hostSettings.hostName}_${config.system.nixos.label}";
                  makeEfiBootable = true;
                  makeBiosBootable = false;
                };
              }
            )
          ]
          ++ installerModules;
      };

      "${hostSettings.hostName}-netboot" = nixpkgs.lib.nixosSystem {
        system = hostSettings.targetSystem;
        specialArgs = {
          inherit inputs evalHost;
          settings = hostSettings;
        };
        modules =
          [
            "${nixpkgs}/nixos/modules/installer/netboot/netboot-minimal.nix"
          ]
          ++ installerModules;
      };
    };
in
{
  flake = {
    nixosConfigurations =
      {
        ${settings.hostName} = mkHost {
          hostDir = ../hosts/rocknas;
          hostSettings = settings;
        };
      }
      // mkInstallers {
        hostDir = ../hosts/rocknas;
        hostSettings = settings;
      };

    nixosModules = {
      core-base = ../modules/core/base.nix;
      core-packages = ../modules/core/packages.nix;
      core-tasks = ../modules/core/tasks.nix;
      core-installer = ../modules/core/installer.nix;
      core-device-scripts = ../modules/core/device-scripts.nix;

      user-admin = ../users/admin;
      user-admin-installer = ../users/admin/installer.nix;

      containers-engine = ../modules/containers/engine.nix;
      container-comet = ../modules/containers/comet.nix;
      container-crowdsec = ../modules/containers/crowdsec.nix;
      container-ersatztv = ../modules/containers/ersatztv.nix;
      container-filebrowser = ../modules/containers/filebrowser.nix;
      container-home-assistant = ../modules/containers/home-assistant.nix;
      container-rdtclient = ../modules/containers/rdtclient.nix;
      container-teamspeak = ../modules/containers/teamspeak.nix;

      service-adguard = ../modules/services/adguard.nix;
      service-arr-suite = ../modules/services/arr-suite.nix;
      service-attic = ../modules/services/attic.nix;
      service-caddy = ../modules/services/caddy.nix;
      service-cloudflare = ../modules/services/cloudflare.nix;
      service-cloudflared = ../modules/services/cloudflared.nix;
      service-cockpit = ../modules/services/cockpit.nix;
      service-filesharing = ../modules/services/filesharing.nix;
      service-pumpkin = ../modules/services/pumpkin.nix;
      service-remote-desktop = ../modules/services/remote-desktop.nix;
      service-router = ../modules/services/router.nix;
      service-tailscale = ../modules/services/tailscale.nix;
      service-torbox-mount = ../modules/services/torbox-mount.nix;
      service-transmission = ../modules/services/transmission.nix;
    };
  };
}
