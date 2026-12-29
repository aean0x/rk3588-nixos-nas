# Shared base NixOS configuration across hosts
{
  config,
  lib,
  pkgs,
  settings,
  ...
}:

{
  # ===================
  # Networking
  # ===================
  networking = {
    hostName = settings.hostName;
    useDHCP = false;
    enableIPv6 = true;
    interfaces.${settings.network.interface} = lib.mkIf (!(settings.enableRouter or false)) {
      ipv4.addresses = [
        {
          address = settings.network.address;
          prefixLength = settings.network.prefixLength;
        }
      ];
    };

    defaultGateway = lib.mkIf (!(settings.enableRouter or false)) settings.network.gateway;
    # Prefer local AdGuard (see settings.network.hostNameservers). Upstream
    # public DNS lives only on AdGuard — host bypass caused uncached EAI_AGAIN
    # storms under concurrent hermes cron (2026-08-06).
    nameservers = settings.network.hostNameservers or [
      settings.network.dnsPrimary
      settings.network.dnsSecondary
    ];

    wireless = lib.mkIf (settings.enableWifi or false) {
      enable = true;
      secretsFile = config.sops.templates.wifiEnv.path;
      networks."${settings.wifiSsid}".psk = "@WIFI_PSK@";
    };
  };

  # ===================
  # SSH & Discovery
  # ===================
  services.openssh = {
    enable = true;
    settings.PasswordAuthentication = settings.allowPasswordAuth;
    settings.PermitRootLogin = "no";
  };

  services.avahi = {
    enable = true;
    nssmdns4 = true;
    publish.enable = true;
    publish.addresses = true;
    # In router mode only advertise on the LAN bridge — the WAN interface
    # gets a CGNAT address that LAN clients can't reach.
    allowInterfaces = lib.mkIf (settings.enableRouter or false) [ "br0" ];
  };

  # avahi-daemon leaves a stale PID file when killed mid-flight during
  # NixOS generation switches, causing the next start to fail with EXCEPTION.
  systemd.services.avahi-daemon.serviceConfig.ExecStartPre =
    "+${pkgs.coreutils}/bin/rm -f /run/avahi-daemon/pid";

  # Prevent "Too many open files" errors with inotify-based file watchers
  boot.kernel.sysctl = {
    "fs.inotify.max_user_watches" = 524288;
    "fs.inotify.max_user_instances" = 512;
  };

  # ===================
  # Nix & System
  # ===================
  nix.settings.trusted-users = [ "@wheel" ];

  time.timeZone = settings.timeZone;
  system.stateVersion = settings.stateVersion;
}
