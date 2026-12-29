# Pumpkin, a Rust Minecraft server.
#
# The unit is services.pumpkin from the root nixpkgs pin. The binary is not.
# That pin's aarch64 pumpkin drv crashes rustc in pumpkin-data. nixpkgs-pumpkin
# is the older pin whose aarch64 binary is already in cache.nixos.org.
# Upstream Pumpkin's flake builds the binary only. It does not export a NixOS module.
#
# Join at minecraft.<domain> on TCP 25565. Not Caddy. Not the Cloudflare
# tunnel. LAN DNS is the AdGuard wildcard. Tailscale is the grey-cloud
# wildcard. There is no WAN path (Starlink CGNAT).
#
# pumpkin.toml is rewritten on every start. whitelist.json is written only
# when it is missing, then left to /whitelist. A password does not belong
# in this file: use passwordFile / secretFile (sops path). The module
# rejects a literal rcon password or Velocity secret.
#
# State is /var/lib/pumpkin. This unit does not read or delete the retired
# Paper world (/var/lib/minecraft) or the BTA world (/var/lib/bta-server).
#
# Lines below that start with # are real options. Remove the # to set them.
# Values in those comments are the upstream defaults unless the comment says
# otherwise. Typed options come from services.pumpkin. The rest are
# pumpkin.toml fields the NixOS module leaves freeform.
{
  config,
  lib,
  pkgs,
  inputs,
  settings,
  ...
}:
let
  javaPort = 25565;
  bedrockPort = 19132;
  bedrockOn = config.services.pumpkin.settings.networking.bedrock.enabled;
  pumpkinPkg = (import inputs.nixpkgs-pumpkin {
    system = pkgs.stdenv.hostPlatform.system;
  }).pumpkin;
in
{
  services.pumpkin = {
    enable = true;
    package = pumpkinPkg;
    openFirewall = true;

    # dataDir = "/var/lib/pumpkin";

    # Written once, when whitelist.json is absent.
    # whitelist.entries = [
    #   {
    #     uuid = "069a79f4-44e9-4726-a5be-fca90e38aaf5";
    #     name = "Notch";
    #   }
    # ];

    settings = {
      default_difficulty = "Peaceful"; # Peaceful | Easy | Normal | Hard
      # default_gamemode = "Survival"; # Survival | Creative | Adventure | Spectator
      # force_gamemode = false;
      # hardcore = false;
      # allow_nether = true;
      # allow_end = true;
      # white_list = false;
      # enforce_whitelist = false;
      # seed = null; # string. Read only when the world is created.
      # spawn_protection = 16; # 0 disables
      # accepts_transfers = true;
      # op_permission_level = 4; # 0, 2, 3, or 4. Upstream rejects 1.
      # tps = 20.0;
      # default_level_name = "world";
      # allow_chat_reports = false; # requires java.online_mode
      # scrub_ips = true;
      # use_favicon = true;
      # favicon_path = null;

      # Private host. Upstream sends a heartbeat to market.pumpkinmc.org.
      telemetry.enabled = false;
      # telemetry.public = false; # community server list
      # telemetry.server_name = null;
      # telemetry.interval_secs = 300; # minimum 60
      # telemetry.endpoint = "https://market.pumpkinmc.org/api/v1/rest/telemetry/heartbeat";

      # WASM plugins live in /var/lib/pumpkin/plugins. Upstream `ppm` installs them.
      # A plugin runs server-side; Java and Bedrock clients stay vanilla.
      # plugins.enabled = true;
      # plugins.hot_reload = false;
      # plugins.allow_unsigned = true;
      # plugins.verify_signatures = true;
      # plugins.max_memory_mb = 64;
      # No TTY under systemd, so pre-approve instead of prompting.
      # plugins.ask_permission_confirmation = false;
      # plugins.allowed_permissions = [ ];
      # plugins.blocked_permissions = [ ];
      # plugins.loopback_only = false;
      # plugins.inherit_env = false;
      # plugins.overrides.my_plugin.max_memory_mb = 128;
      # plugins.overrides.my_plugin.allowed_permissions = [ "network:tcp" ];

      # pvp.enabled = true;
      # pvp.hurt_animation = true;
      # pvp.protect_creative = true;
      # pvp.knockback = true;
      # pvp.swing = true;

      # world.autosave_ticks = 6000; # 0 disables
      # world.lighting = "default"; # default | full | dark
      # world.chunk.type = "anvil"; # anvil | linear | pump
      # world.chunk.write_in_place = false; # anvil only
      # world.chunk.compression.algorithm = "LZ4"; # GZip | ZLib | LZ4 | Custom
      # world.chunk.compression.level = 6;

      # logging.enabled = true;
      # logging.file = "latest.log";
      # logging.color = true;
      # logging.timestamp = true;
      # logging.threads = true;

      # commands.use_console = true;
      # commands.use_tty = true;
      # commands.log_console = true;
      # commands.broadcast_console_to_ops = true;
      # commands.default_op_level = 0; # 0..4

      # chat.format = "<{DISPLAYNAME}> {MESSAGE}";

      # player_data.save_player_data = true;
      # player_data.save_player_cron_interval = 300;
      # advancement.save_advancements = true;
      # recipe.send_recipes = true;
      # fun.april_fools = true;
      # plugins.blocked_permissions = [ ];

      # resource_pack.java.enabled = false;
      # resource_pack.java.url = "";
      # resource_pack.java.sha1 = "";
      # resource_pack.java.prompt_message = "";
      # resource_pack.java.force = false;
      # resource_pack.bedrock.enabled = false;
      # resource_pack.bedrock.force = false;
      # resource_pack.bedrock.packs = [ ];

      # server_links.enabled = true;
      # server_links.website = "";
      # server_links.community = "";
      # server_links.support = "";
      # server_links.status = "";
      # server_links.feedback = "";
      # server_links.forums = "";
      # server_links.news = "";
      # server_links.announcements = "";
      # server_links.bug_report = "https://github.com/Pumpkin-MC/Pumpkin/issues";
      # server_links.custom.discord = "https://discord.gg/example";

      networking = {
        java = {
          address = "0.0.0.0:${toString javaPort}";
          motd = "minecraft.${settings.domain}";
          max_players = 20; # 0 disables the cap. Upstream default is 1000.
          # Upstream view distance is 16 and simulation distance is 10.
          # This host is 8 GiB and also runs AdGuard, Home Assistant, and Hermes.
          view_distance = 10; # 2..64
          simulation_distance = 8; # 2..64
          # online_mode = true; # requires encryption
          # encryption = true;
          # keep_alive_time = 15;
          # enabled = true;
          # compression.enabled = true;
          # compression.threshold = 256;
          # compression.level = 4;
          # authentication.enabled = true;
          # authentication.connect_timeout = 5000;
          # authentication.read_timeout = 5000;
          # authentication.prevent_proxy_connections = false;
          # authentication.player_profile.allow_banned_players = false;
          # authentication.textures.enabled = true;
        };

        # NixOS default is off. The 0.2.0 binary default is on.
        # The bind key is nethernet.address. bedrock.address is ignored by
        # this release, but openFirewall still reads it for the UDP port.
        # NetherNet needs TCP (signaling) and UDP (ICE) on the same port.
        # This module opens both on the LAN and on tailscale0 when enabled.
        # bedrock.enabled = false;
        # bedrock.address = "0.0.0.0:19132";
        # bedrock.online_mode = true;
        # bedrock.max_players = 20;
        # bedrock.view_distance = 10;
        # bedrock.simulation_distance = 8;
        # bedrock.motd = "minecraft.${settings.domain}";
        # bedrock.username_prefix = ".";
        # bedrock.replace_username_spaces = true;
        # bedrock.chunk_caching = true;
        # bedrock.authentication.enabled = true;
        # bedrock.nethernet.enabled = true;
        # bedrock.nethernet.address = "0.0.0.0:19132";

        # query.enabled = true;
        # query.address = "0.0.0.0:25565"; # UDP. openFirewall does not open it.

        # lan_broadcast.enabled = false;
        # lan_broadcast.motd = null;
        # lan_broadcast.port = null;

        # Bind loopback. Do not set rcon.password (rejected, Nix store).
        # rcon.enabled = false;
        # rcon.address = "127.0.0.1:25575";
        # rcon.passwordFile = "/run/secrets/pumpkin-rcon-password"; # declare the sops key first
        # rcon.max_connections = 10;
        # rcon.logging.commands = true;
        # rcon.logging.wrong_password = true;

        # proxy.enabled = false;
        # proxy.velocity.enabled = false;
        # proxy.velocity.secretFile = "/run/secrets/pumpkin-velocity-secret"; # declare the sops key first
        # proxy.bungeecord.enabled = false;
      };
    };
  };

  # openFirewall opens UDP for Bedrock but not the TCP signaling port.
  networking.firewall.allowedTCPPorts = lib.optionals bedrockOn [ bedrockPort ];

  # tailscale0 does not inherit networking.firewall.allowedTCPPorts.
  networking.firewall.interfaces.tailscale0 = {
    allowedTCPPorts = [ javaPort ] ++ lib.optionals bedrockOn [ bedrockPort ];
    allowedUDPPorts = lib.optionals bedrockOn [ bedrockPort ];
  };

  systemd.services.pumpkin.serviceConfig = {
    MemoryHigh = "1G";
    MemoryMax = "2G";
    MemorySwapMax = "1G";
    # Below Hermes (+500). AdGuard and Home Assistant stay preferred (-500).
    OOMScoreAdjust = 100;
  };
}
