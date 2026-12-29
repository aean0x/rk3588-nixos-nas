# Private Attic binary cache for the tailnet.
#
# atticd binds loopback only. Tailscale serve publishes it on HTTPS :8445;
# the cache is public for pulls on the tailnet, but pushing requires a token.
# The cache keeps locally built derivations (patched omp, CUDA llama-cpp,
# rocknas builds) so other hosts do not compile them from source.
{
  config,
  lib,
  pkgs,
  settings,
  ...
}: let
  hostPort = lib.last (lib.splitString "/" settings.atticPublicUrl);
  hostOnly = lib.head (lib.splitString ":" hostPort);
in {
  services.atticd = {
    enable = true;
    environmentFile = config.sops.templates.atticdEnv.path;

    settings = {
      listen = "127.0.0.1:8080";
      allowed-hosts = [
        hostPort
        hostOnly
        "127.0.0.1:8080"
        "localhost:8080"
      ];
      api-endpoint = "${settings.atticPublicUrl}/";

      garbage-collection.default-retention-period = "180 days";
    };
  };

  # Uploads peak around 1.2 GiB on this 8 GiB host; cap to protect Hermes,
  # AdGuard, and Home Assistant.
  systemd.services.atticd.serviceConfig.MemoryMax = "2G";

  networking.firewall.interfaces.tailscale0.allowedTCPPorts = [8445];

  # No `tailscale serve reset`: that drops every other mapping on rocknas.
  systemd.services.attic-tailscale-serve = {
    description = "Publish the Attic binary cache on Tailscale HTTPS port 8445";
    after = [
      "atticd.service"
      "tailscaled.service"
      "tailscaled-autoconnect.service"
    ];
    wants = [
      "atticd.service"
      "tailscaled.service"
    ];
    requires = ["tailscaled-autoconnect.service"];
    wantedBy = ["multi-user.target"];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      TimeoutStartSec = "120s";
    };
    path = [pkgs.tailscale];
    script = ''
      set -u
      for _ in $(seq 1 60); do
        if tailscale serve --bg --yes --https=8445 http://127.0.0.1:8080; then
          exit 0
        fi
        sleep 2
      done
      echo "attic-tailscale-serve: tailscale serve did not apply" >&2
      exit 1
    '';
  };
}
