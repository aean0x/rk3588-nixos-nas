# ErsatzTV: custom live IPTV channels from local media under /media/Videos.
# UI :8409 — M3U at /iptv/channels.m3u — LAN Caddy tv.<domain>
# Docs: https://ersatztv.org/docs/installation/docker
#
# Local media: host /media/Videos → container /media/library
#   (matches LibraryPath already in ersatztv.sqlite3).
# Seed demo music-video channels: scripts/oneshot/ersatztv-seed-music.sh
#
# Playback is stream copy. The Next engine copies h264 and hevc.
# It transcodes any other codec. An overlay drops the old 480p size cap.
# See IPTV.md.
{
  config,
  lib,
  settings,
  ...
}:
let
  port = 8409;
  host = "tv.${settings.domain}";
  dataDir = "/var/lib/ersatztv";
  videosMount = "/media/Videos";
  # TorBox account, read-only over WebDAV, plus the symlink tree that gives it a
  # show/season shape. Both extra roots hold overflow shows only.
  torboxMount = "/mnt/torbox";
  cloudTree = "/var/lib/cartoon-channel/cloud";
  image = "ghcr.io/ersatztv/legacy:latest";
in
{
  virtualisation.oci-containers.containers.ersatztv = {
    image = image;
    environment = {
      TZ = settings.timeZone;
      # tailscale serve owns the tailscale0:8409 socket; bind loopback only.
      ASPNETCORE_URLS = "http://127.0.0.1:${toString port}";
    };
    volumes = [
      "${dataDir}:/config"
      # Filler only. Shows are served from the TorBox account, so the local
      # download tree stays on disk but out of the container: a show lives in
      # exactly one root, and for shows that root is /media/cloud.
      "${videosMount}/Music Videos:/media/library/Music Videos:ro"
      "${videosMount}/Other Videos:/media/library/Other Videos:ro"
      "${torboxMount}:/media/torbox:ro"
      "${cloudTree}:/media/cloud:ro"
    ];
    extraOptions = [
      # Scratch for HLS segments. The profile does not encode.
      "--tmpfs=/transcode:rw,noexec,nosuid,size=1g"
    ];
    networks = [ "host" ];
    autoStart = true;
  };

  systemd.services.docker-ersatztv = {
    # Never start against an empty /media/torbox: the scanner would index the
    # cloud tree as missing files and drop those shows. `partOf` restarts this
    # unit whenever the mount restarts, which also drops the stale FUSE bind
    # that a restarted rclone leaves behind. Do not ask for the restart from
    # inside the mount's own start job: that is an ordering cycle, and systemd
    # breaks it by cancelling the mount start.
    requires = [ "torbox-mount.service" ];
    after = [ "torbox-mount.service" ];
    partOf = [ "torbox-mount.service" ];
    unitConfig = {
      StartLimitIntervalSec = 0;
    };
    serviceConfig = {
      Restart = lib.mkForce "always";
      RestartSec = 30;
    };
    preStart = ''
      install -d -m 0755 ${dataDir}/next/channel-config-overlays
      cat > ${dataDir}/next/channel-config-overlays/default.json <<'EOF'
      {
        "version": "https://ersatztv.org/channel/version/0.1.2",
        "normalization": {
          "video": {
            "width": null,
            "height": null,
            "bitrate_kbps": 15000,
            "buffer_kbps": 30000
          }
        }
      }
      EOF
    '';
  };

  networking.firewall.allowedTCPPorts = [ port ];

  # LAN-only HTTPS (not in caddy.externalHosts). IPTV clients can also use
  # plain HTTP on settings.network.address port 8409. That is often more reliable on smart TVs.
  services.caddy.proxyServices = {
    "${host}" = port;
  };
}
