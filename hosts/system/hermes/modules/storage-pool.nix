# Main storage pool (/media, btrfs RAID) inside the Hermes workspace.
#
# The agent and WebUI jails see the state dir /var/lib/hermes at /data, and
# that root is the shared workspace (services.hermesPnP.workspace). The pool
# shows up as /data/storage in both jails, i.e. host
# /var/lib/hermes/storage.
#
# Why not /var/lib/hermes/workspace/storage: `./deploy clean-hermes-state`
# runs `find /var/lib/hermes/workspace -mindepth 1 -delete`, which crosses
# mount points and would wipe the pool through a bind mount there.
#
# Why explicit container volumes: docker bind-mounts /var/lib/hermes into the
# jails non-recursively, so a host bind mount under it would show up as an
# empty directory inside the jail. The host bind mount below only keeps the
# host view (and FileBrowser-style host tools) consistent.
#
# Permissions: the pool is nobody:media 2775/0664 (filesharing.nix). The
# jails run as the hermes uid, and the agent entrypoint drops privileges with
# `setpriv --init-groups`, which rebuilds supplementary groups from the
# container's own /etc/group — host groups and docker --group-add do not
# survive it. A POSIX ACL for the hermes user is keyed by uid, so it holds
# regardless. The ACL is re-applied at boot and after the share sanitizer
# rewrites modes (timer + pool-root path watch below).
{
  config,
  lib,
  pkgs,
  ...
}:
let
  agent = config.services.hermes-agent;

  poolRoot = "/media";
  mountName = "storage";
  hostMount = "${agent.stateDir}/${mountName}";
  jailMount = "/data/${mountName}";

  # One-line toggle: set to false to expose the pool read-only.
  writable = true;
  mode = if writable then "rw" else "ro";

  volume = "${poolRoot}:${jailMount}:${mode}";

  # Grant rwx on files too: harmless on media, and keeps the entry simple.
  acl = pkgs.writeShellApplication {
    name = "hermes-storage-pool-acl";
    runtimeInputs = [ pkgs.acl ];
    text = ''
      # Grant the hermes user access to the whole pool, and default ACLs so
      # files and directories created later (SMB/NFS guest, arr suite, the
      # agent itself) inherit it.
      if [ ! -d ${poolRoot} ]; then
        echo "hermes-storage-pool-acl: ${poolRoot} missing, nothing to do"
        exit 0
      fi
      setfacl -R -m u:${agent.user}:rwx ${poolRoot}
      find ${poolRoot} -type d -exec setfacl -m d:u:${agent.user}:rwx {} +
    '';
  };
in
{
  # Host view: /var/lib/hermes/storage → /media.
  fileSystems.${hostMount} = {
    device = poolRoot;
    fsType = "none";
    options = [
      "bind"
      "nofail"
    ]
    ++ lib.optional (!writable) "ro";
  };

  # Jail view: the gateway/terminal jail and the WebUI jail.
  services.hermes-agent.container.extraVolumes = [ volume ];
  services.hermesPnP.webui.container.extraVolumes = [ volume ];

  # The mount point must exist before the jails bind it, otherwise docker
  # creates it as root:root.
  systemd.tmpfiles.rules = [
    "d ${hostMount} 0750 ${agent.user} ${agent.group} - -"
  ];

  systemd.services.hermes-storage-pool-acl = {
    description = "Grant the hermes user ACL access to the /media pool";
    wantedBy = [ "multi-user.target" ];
    after = [
      "media.mount"
      "files-media-sanitize-boot.service"
    ];
    unitConfig.ConditionPathIsDirectory = poolRoot;
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = false;
      ExecStart = "${acl}/bin/hermes-storage-pool-acl";
      Nice = 10;
      IOSchedulingClass = "idle";
    };
  };

  # Keep the ACL fresh: the sanitizer's chmod (boot, hourly, on pool-root
  # change) rewrites the ACL mask, and files that arrive without an inherited
  # default ACL need a named entry. Mirror its cadence: pool-root changes
  # plus hourly.
  systemd.paths.hermes-storage-pool-acl = {
    wantedBy = [ "multi-user.target" ];
    pathConfig = {
      PathChanged = poolRoot;
      TriggerLimitBurst = 3;
      TriggerLimitIntervalSec = "60s";
    };
  };

  systemd.timers.hermes-storage-pool-acl = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "3min";
      OnUnitActiveSec = "1h";
      Persistent = true;
    };
  };
}
