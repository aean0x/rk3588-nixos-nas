# GBrain source checkouts on the host, and the optional owner bootstrap token.
#
# Layout (live on rocknas since 2026-12-10):
#   /srv/gbrain         hermes:hermes 0755
#   /srv/gbrain/work    `work` source checkout (git, origin aean0x/gbrain-work)
#   /srv/gbrain/.gbrain-owner-<sha256>.json
#                       gbrain's ownership reservation for the checkout. gbrain
#                       creates it beside the checkout and page writes fail with
#                       `recovery_required` when it cannot ("Cannot reserve the
#                       physical checkout privately"). The old location
#                       /srv/gbrain-work sat directly under root-owned /srv,
#                       which is why it moved under /srv/gbrain. Never delete
#                       the marker.
#
# Which directory a source uses is DB state (`gbrain sources set-path`), not
# Nix. tmpfiles only guarantees the directories exist with the right owner on
# a fresh install or after a wipe. `d` creates and adjusts the directory
# itself; it never touches or removes files inside it, so the marker is safe.
{
  config,
  lib,
  ...
}:
let
  gbrainEnabled = config.services.hermesPnP.gbrain.enable;
  agent = config.services.hermes-agent;
  hasAdminBootstrap = config.sops.secrets ? gbrain_admin_bootstrap_token;
in
{
  config = lib.mkIf gbrainEnabled {
    systemd.tmpfiles.rules = [
      "d /srv/gbrain 0755 ${agent.user} ${agent.group} - -"
      "d /srv/gbrain/work 0755 ${agent.user} ${agent.group} - -"
    ];

    # Owner bootstrap token. Without GBRAIN_ADMIN_BOOTSTRAP_TOKEN, `gbrain
    # serve --http` generates a new admin token on every start and keeps it in
    # memory only, so `gbrain mcp grant` / `gbrain auth register-client`
    # against the running serve cannot authenticate and need the serve
    # stopped. A fixed token from sops makes those admin calls work with no
    # downtime. The secret is optional (secrets/sops.nix declares it only when
    # secrets.yaml has the key); the `-` prefix also tolerates a missing file.
    systemd.services.gbrain-mcp-http.serviceConfig = lib.mkIf hasAdminBootstrap {
      EnvironmentFile = [ "-${config.sops.templates.gbrainAdminEnv.path}" ];
    };
  };
}
