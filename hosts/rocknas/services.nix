# Service module imports for rocknas
# Enable/disable services by uncommenting their import lines.
# Service-specific configuration (ports, containers, etc.) lives in each module.
{
  imports = [
    ../../modules/services/cockpit.nix # Web-based system management
    ../../modules/services/tailscale.nix # Tailscale VPN (native)
    # ../../modules/services/cloudflare.nix # Cloudflare DDNS (apex A/AAAA; not enough alone under CGNAT)
    # ../../modules/services/cloudflared.nix # Cloudflare Tunnel (public HTTPS behind Starlink CGNAT)
    # ../../modules/services/remote-desktop.nix # XFCE + xrdp (unused)
    # ../../modules/services/arr-suite.nix # Parked: Nixarr Sonarr+Radarr. Do not eval; jellyfin-12 patch is stale.
    # ../../modules/services/transmission.nix # Torrent client with VPN killswitch
    ../../modules/services/caddy.nix # Reverse proxy with automatic HTTPS
    ../../modules/services/adguard.nix # AdGuard Home DNS (port 53, web UI 3000) — enable after deploy
    ../../modules/services/pumpkin.nix # Pumpkin Minecraft (Java TCP 25565)
    ../../modules/services/filesharing.nix # NFS + Samba guest share of entire /media pool
    ../../modules/services/torbox-mount.nix # TorBox account over read-only WebDAV (rclone)
    ../../modules/services/router.nix # Router: NAT + WiFi AP + DHCP — enable in settings.nix
    ./hermes # Hermes Agent (hermes-pnp consumer)
  ];
}
