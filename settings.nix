# System settings - edit for your fork
# Secrets (passwords, WiFi PSK, API keys) go in secrets/secrets.yaml
# Personal file-share usernames/dirnames: sops (files_home_*_username/dirname) — not here
{
  # System identification
  hostName = "rocknas";
  description = "ROCK5 ITX NAS Server";
  timeZone = "Europe/Berlin";

  # Admin user
  adminUser = "user";
  setupPassword = "nixos"; # Temp password for ISO SSH access

  # Site commit identity. Wired in users/admin/default.nix.
  # github.com HTTPS PAT helper is hermes-pnp (credential.helper).
  programs.git = {
    enable = true;
    config.user = {
      name = "aean0x";
      email = "3682177+aean0x@users.noreply.github.com";
    };
  };

  # SSH configuration
  allowPasswordAuth = false;

  # SSH public keys for authentication (one per line)
  # Get your key with: cat ~/.ssh/id_ed25519.pub
  sshPubKeys = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICB8EtGX5PD1QPF/jrdd5G+fQy4tV2L3fhCY1dhZc4ep workstation"
    # "ssh-ed25519 AAAA... user@laptop"
  ];

  # Public domain. Service modules create the subdomains.
  domain = "aean.io";

  # Cloudflare Tunnel ID (non-secret). Empty = public tunnel off (LAN Caddy only).
  # Bootstrap: ./scripts/setup-cloudflare-tunnel.sh
  # Hostnames: services.cloudflareTunnel.proxyServices in each module (like caddy.proxyServices).
  cloudflareTunnelId = "f5ef5a5a-7c69-47c2-94f5-4ca71d3e63fc";

  # MagicDNS issuer for `gbrain serve --public-url`.
  # The Tailscale serve listeners in services/tailscale.nix must use this port.
  gbrainPublicUrl = "https://rocknas.tail43e0ee.ts.net:8443";

  # Tailscale HTTPS endpoint of the private Attic binary cache (services/attic.nix).
  atticPublicUrl = "https://rocknas.tail43e0ee.ts.net:8445";

  # Repository (format: "owner/repo")
  repoUrl = "aean0x/rock-5-nas";

  # Network configuration (static IP)
  network = {
    interface = "enP4p65s0"; # Rock 5 ITX primary ethernet
    address = "192.168.1.200";
    prefixLength = 24;
    gateway = "192.168.1.1";
    # AdGuard Home *upstream* resolvers (public recursive). Not host resolv.conf.
    dnsPrimary = "1.1.1.1";
    dnsSecondary = "8.8.8.8";
    # Host /etc/resolv.conf. Prefer on-box AdGuard via loopback so hermes/cron
    # get AGH's real cache (sub-ms hits). Public only as last-resort if AGH is
    # mid-restart — glibc fails over on timeout, not on successful block answers.
    # Do NOT point AGH upstream at these (loop). See modules/services/adguard.nix.
    hostNameservers = [
      "127.0.0.1"
      "1.1.1.1"
    ];
  };

  # nix-pc wired NIC. The wake service reads this MAC.
  # Do not copy it into a second file.
  nixPcWol = {
    mac = "c8:7f:54:09:93:58";
  };

  # Optional WiFi (client mode — mutually exclusive with router mode)
  enableWifi = false;
  wifiSsid = "SKYNET";

  # Router mode — configure in services/router.nix
  enableRouter = false;

  # Thread radio (uncomment and set if you have a Thread USB adapter)
  threadRadioPath = "/dev/serial/by-id/usb-Nabu_Casa_ZBT-2_DCB4D910EF08-if00";
  baudRate = 460800;

  # Build systems
  hostSystem = "x86_64-linux"; # System building the ISO
  targetSystem = "aarch64-linux";
  stateVersion = "25.11";

  # Kernel version (e.g., linuxPackages_6_18, linuxPackages_latest)
  kernelPackage = "linuxPackages_7_3";

  # GBrain brain work (takes extraction, query expansion). Non-thinking on
  # purpose: DeepSeek's thinking mode spends maxTokens on reasoning, so dense
  # pages truncate at every cap and the phase re-bills them forever.
  gbrainChatModel = "openrouter:qwen/qwen3-235b-a22b-2507";

  # Telegram DM topics for Hermes gateway (threaded mode).
  telegramDmTopics = [
    {
      chat_id = 7565307130;
      topics = [
        {
          name = "Updates";
          thread_id = 8417;
        }
        {
          name = "Feeds";
          thread_id = 8408;
        }
        {
          name = "Alerts";
          thread_id = 8410;
        }
      ];
    }
  ];
}
