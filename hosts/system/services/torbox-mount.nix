{ config, pkgs, ... }:
# Read-only view of the TorBox account over its WebDAV endpoint.
#
# The mount is deliberately outside /media: filesharing.nix chowns every path
# under /media on a timer, which would walk this FUSE tree and stall.
#
# Nothing is stored locally. The credential is read from sops at unit start,
# obscured into /run, and never written to the store.
let
  mountPoint = "/mnt/torbox";
  cacheDir = "/var/cache/rclone";
  conf = "/run/rclone-torbox.conf";

  writeConf = pkgs.writeShellScript "rclone-torbox-conf" ''
    set -eu
    umask 077
    pass=$(rclone obscure "$(cat ${config.sops.secrets.torbox_api_key.path})")
    printf '[torbox]\ntype = webdav\nurl = https://webdav.torbox.app\nvendor = other\nuser = torbox\npass = %s\n' "$pass" > ${conf}
  '';

  waitMount = pkgs.writeShellScript "wait-torbox-mount" ''
    set -eu
    for _ in $(seq 1 60); do
      if ${pkgs.util-linux}/bin/mountpoint -q ${mountPoint} && ls ${mountPoint} >/dev/null 2>&1; then
        exit 0
      fi
      sleep 2
    done
    echo "torbox mount did not become readable" >&2
    exit 1
  '';
in
{
  systemd.tmpfiles.rules = [
    "d ${mountPoint} 0755 root root - -"
    "d ${cacheDir} 0700 root root - -"
  ];

  systemd.services.torbox-mount = {
    description = "TorBox account over read-only WebDAV (rclone)";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network-online.target" "sops-install-secrets.service" ];
    path = [ pkgs.rclone pkgs.coreutils pkgs.getent ];
    serviceConfig = {
      Type = "simple";
      ExecStartPre = writeConf;
      # The directory cache is short on purpose: a torrent submitted a minute
      # ago has to appear while the indexer waits for it. A root listing is one
      # PROPFIND (648 KB, ~6 s).
      ExecStart = ''
        ${pkgs.rclone}/bin/rclone mount torbox: ${mountPoint} \
          --config ${conf} \
          --read-only \
          --allow-other \
          --vfs-cache-mode full \
          --cache-dir ${cacheDir} \
          --vfs-cache-max-size 60G \
          --vfs-cache-max-age 24h \
          --vfs-cache-poll-interval 1m \
          --dir-cache-time 30s \
          --poll-interval 0 \
          --buffer-size 32M \
          --vfs-read-ahead 32M \
          --vfs-read-chunk-size 8M \
          --vfs-read-chunk-size-limit 64M \
          --low-level-retries 20 \
          --retries 5 \
          --timeout 5m \
          --contimeout 30s \
          --umask 022
      '';
      ExecStartPost = waitMount;
      # TorBox runs scheduled maintenance windows where every host redirects to
      # its status page. Keep retrying: a recovered endpoint must remount
      # without a reboot.
      Restart = "always";
      RestartSec = 5;
      TimeoutStartSec = "300";
    };
    unitConfig.StartLimitIntervalSec = 0;
  };
}
