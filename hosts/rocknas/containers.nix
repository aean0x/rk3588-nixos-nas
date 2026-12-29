# Container module imports for rocknas
# Enable/disable containers by uncommenting their import lines.
# Container modules live in ../../modules/containers/
{
  imports = [
    ../../modules/containers/engine.nix
    ../../modules/containers/home-assistant.nix
    # ../../modules/containers/filebrowser.nix  # replaced by NFS/SMB Files shares (modules/services/filesharing.nix)
    # ../../modules/containers/teamspeak.nix
    ../../modules/containers/crowdsec.nix
    # ../../modules/containers/comet.nix  # Stremio addon decommissioned (comet + comet-postgres)
    # torbox-media-center removed — FUSE index idled ~1.5GiB; local /media share instead
    ../../modules/containers/ersatztv.nix
    ../../modules/containers/rdtclient.nix # TorBox debrid client (qBittorrent API for Sonarr/Radarr)
  ];
}
