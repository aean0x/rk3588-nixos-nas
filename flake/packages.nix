# Installer image packages (built on workstation hostSystem)
{
  self,
  inputs,
  settings,
  ...
}:
let
  inherit (inputs) nixpkgs;
in
{
  perSystem =
    { system, ... }:
    {
      packages = nixpkgs.lib.optionalAttrs (system == settings.hostSystem) {
        iso = self.nixosConfigurations."${settings.hostName}-ISO".config.system.build.isoImage;
        netboot =
          let
            cfg = self.nixosConfigurations."${settings.hostName}-netboot".config.system.build;
            ipxeArm64 = nixpkgs.legacyPackages.${system}.pkgsCross.aarch64-multiplatform.ipxe;
          in
          nixpkgs.legacyPackages.${system}.runCommand "netboot-${settings.hostName}" { } ''
            mkdir -p $out
            ln -s ${cfg.kernel}/Image $out/Image
            ln -s ${cfg.netbootRamdisk}/initrd $out/initrd
            cp ${cfg.netbootIpxeScript}/netboot.ipxe $out/netboot.ipxe
            cp ${ipxeArm64}/snp.efi $out/snp.efi
          '';
      };
    };
}
