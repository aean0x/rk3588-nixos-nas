# ErsatzTV Next standalone, channel 2: Cartoon Network Classic.
# The local scheduler writes lineup/channel/playout/XMLTV files under
# /var/lib/cartoon-channel/next. M3U at /channels.m3u, XMLTV at /xmltv.xml,
# HLS at /channel/2.m3u8. This build has no UI. See IPTV.md.
{
  config,
  lib,
  pkgs,
  settings,
  ...
}:
let
  port = 8409;
  nextPort = 8410;
  host = "tv.${settings.domain}";
  nextDir = "/var/lib/cartoon-channel/next";
  cloudTree = "/var/lib/cartoon-channel/cloud";
  torboxMount = "/mnt/torbox";
  sourceRoot = "/media/.cartoon-src";
  videosMount = "/media/Videos";
  sourceFiles = ./ersatztv/cartoon-channel;

  cartoonChannel = pkgs.writeShellApplication {
    name = "cartoon-channel";
    runtimeInputs = [
      pkgs.python3
      pkgs.ffmpeg-headless
      pkgs.tzdata
    ];
    text = ''
      export PYTHONTZPATH="${pkgs.tzdata}/share/zoneinfo"
      exec python3 ${sourceFiles}/scheduler.py "$@"
    '';
  };
in
{
  virtualisation.oci-containers.containers.ersatztv = {
    image = "ghcr.io/ersatztv/next:v0.2.11";
    environment = {
      TZ = settings.timeZone;
    };
    volumes = [
      "${nextDir}:/config"
      "${cloudTree}:/media/cloud:ro"
      "${torboxMount}:/media/torbox:ro"
      "${videosMount}/Music Videos:/media/library/Music Videos:ro"
      "${videosMount}/Other Videos:/media/library/Other Videos:ro"
      "${sourceRoot}:/media/bumpers:ro"
    ];
    extraOptions = [
      # Scratch for HLS segments.
      "--tmpfs=/transcode:rw,noexec,nosuid,size=1g"
    ];
    networks = [ "host" ];
    autoStart = true;
  };

  systemd.services.cartoon-channel-plan = {
    description = "Plan the Cartoon Network Classic playout";
    wantedBy = [ "multi-user.target" ];
    requires = [ "torbox-mount.service" ];
    after = [ "local-fs.target" "torbox-mount.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${cartoonChannel}/bin/cartoon-channel plan";
      Nice = 10;
    };
  };

  systemd.timers.cartoon-channel-plan = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "45s";
      OnUnitActiveSec = "5min";
      Unit = "cartoon-channel-plan.service";
    };
  };

  systemd.services.cartoon-channel-index = {
    description = "Refresh cartoon-channel assets and episode index";
    requires = [ "torbox-mount.service" ];
    after = [ "local-fs.target" "torbox-mount.service" ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${cartoonChannel}/bin/cartoon-channel index";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  systemd.timers.cartoon-channel-index = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 04:00:00";
      Persistent = true;
      Unit = "cartoon-channel-index.service";
    };
  };

  systemd.tmpfiles.rules = [
    "d ${nextDir} 0755 1000 1000 - -"
    "d ${nextDir}/playout 0755 1000 1000 - -"
    "d ${nextDir}/xmltv 0755 1000 1000 - -"
    "d ${nextDir}/channels 0755 1000 1000 - -"
    "d ${nextDir}/channels/2 0755 1000 1000 - -"
    "d ${nextDir}/hls 0755 1000 1000 - -"
  ];

  systemd.services.docker-ersatztv = {
    requires = [
      "torbox-mount.service"
      "cartoon-channel-plan.service"
    ];
    after = [
      "torbox-mount.service"
      "cartoon-channel-plan.service"
    ];
    partOf = [ "torbox-mount.service" ];
    unitConfig = {
      StartLimitIntervalSec = 0;
    };
    serviceConfig = {
      Restart = lib.mkForce "always";
      RestartSec = 30;
    };
  };

  environment.etc."cartoon-channel/channel.json".source = sourceFiles + "/channel.json";
  environment.etc."cartoon-channel/catalogue.csv".source = sourceFiles + "/catalogue.csv";
  environment.etc."cartoon-channel/music-blocklist.json".source = sourceFiles + "/music-blocklist.json";
  environment.systemPackages = [ cartoonChannel ];

  networking.firewall.allowedTCPPorts = [ port ];

  # LAN-only HTTPS (not in caddy.externalHosts). Caddy also owns plain HTTP
  # on the LAN address at :8409 and proxies to the loopback Next listener, so
  # old /iptv/* guide URLs work on both the IP and the domain.
  services.caddy.proxyServices = {
    "${host}" = nextPort;
  };
  services.caddy.proxyStripPrefix = {
    "${host}" = "/iptv";
  };
  services.caddy.plainHttpProxies = {
    "${settings.network.address}:${toString port}" = {
      upstream = nextPort;
      stripPrefix = "/iptv";
    };
  };
}
