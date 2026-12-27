# SOPS secrets configuration
# Decrypted at runtime via sops-nix
{
  config,
  lib,
  settings,
  ...
}:
let
  wifiEnabled = settings.enableWifi or false;

  # Optional secret: the GBrain owner bootstrap token. sops-nix fails the
  # build when a declared secret is missing from the sops file, so declare it
  # only once the key exists in secrets.yaml. Key names are plaintext in a
  # sops file (only values are encrypted), so this needs no decryption.
  hasGbrainAdminBootstrap = lib.any (
    line: lib.hasPrefix "gbrain_admin_bootstrap_token:" line
  ) (lib.splitString "\n" (builtins.readFile ./secrets.yaml));

  # Curated secrets for Hermes Agent.
  # Hermes reads these from $HERMES_HOME/.env at startup.
  # prettier-ignore
  hermesSecrets = {
    XAI_API_KEY = "xai_api_key";
    OPENROUTER_API_KEY = "openrouter_api_key";
    OPENAI_API_KEY = "openrouter_api_key";
    ANTHROPIC_API_KEY = "anthropic_api_key";
    BRAVE_API_KEY = "brave_search_api_key";
    # Hermes brave_free web backend reads BRAVE_SEARCH_API_KEY (not BRAVE_API_KEY).
    BRAVE_SEARCH_API_KEY = "brave_search_api_key";
    TELEGRAM_BOT_TOKEN = "telegram_bot_token";
    # Pre-authorizes the admin so the gateway allows access on first boot without DM pairing.
    TELEGRAM_ALLOWED_USERS = "telegram_admin_id";
    TELEGRAM_ADMIN_ID = "telegram_admin_id";
    # Cron `deliver=all` + gateway home channel (bare `deliver=telegram`) resolve
    # from this env var, not config.yaml — which is HERMES_MANAGED (read-only), so
    # `/sethome` never persisted. Reuse the admin DM id; no new secret needed.
    TELEGRAM_HOME_CHANNEL = "telegram_admin_id";
    GOOGLE_PLACES_API_KEY = "google_places_api_key";
    BROWSERLESS_API_TOKEN = "browserless_api_token";
    # Hermes Home Assistant toolset/platform expect HASS_* (not HA_*).
    HASS_TOKEN = "ha_token";
    HASS_URL = "ha_url";
    GOOGLE_API_KEY = "google_api_key";
    GEMINI_API_KEY = "google_api_key";
    # CLAWHUB_TOKEN = "clawhub_token";
    # X_API_KEY = "x_api_key";
    # X_API_SECRET = "x_api_secret";
    # X_ACCESS_TOKEN = "x_access_token";
    # X_ACCESS_SECRET = "x_access_secret";
    # X_BEARER_TOKEN = "x_bearer_token";
    GITHUB_TOKEN = "github_pat";
    BTC_WALLET_KEY = "btc_wallet_key";
    # GBrain embeddings (gbrain embed --stale / dream).
    ZEROENTROPY_API_KEY = "zeroentropy_api_key";
    # Firecrawl (Hermes web_extract / scrape backend).
    FIRECRAWL_API_KEY = "firecrawl_api_key";
    # Hermes OpenAI-compatible API server (loopback clients).
    # Distinct from OPENAI_API_KEY above (that one is OpenRouter for LLM routing).
    # Enabled so the WebUI's gateway liveness/health probe can reach the agent's
    # api_server adapter (:8642) over host loopback — otherwise the dashboard
    # falls back to stale gateway_state.json and reports the gateway dead.
    API_SERVER_KEY = "hermes_api_server_key";
    # Hermes WebUI / agent TTS (server-side ElevenLabs).
    ELEVENLABS_API_KEY = "elevenlabs_api_key";
    # Native DeepSeek provider (delegation/aux can use provider=deepseek).
    DEEPSEEK_API_KEY = "deepseek_api_key";
    # Desktop / hermes serve session token. Unused while container.enable
    # is on (official backend.mode is native-only). Keep in hermesEnv so a
    # future native Desktop switch has it.
    HERMES_DASHBOARD_SESSION_TOKEN = "hermes_dashboard_session_token";
    # COMPOSIO_API_KEY = "composio_api_key";
    # Banking MCP keys stay off this env: mcp-proxy (BankSync) and
    # obi-mcp-http LoadCredential (open-banking.io) inject them.
  };
in
{
  sops = {
    defaultSopsFile = ./secrets.yaml;
    age.keyFile = "/var/lib/sops-nix/key.txt";

    secrets = lib.mkMerge [
      {
        user_hashedPassword = { };
        tailscale_authKey = { };
        openrouter_api_key = { };
        google_api_key = { };
        anthropic_api_key = { };
        brave_search_api_key = { };
        telegram_bot_token = { };
        composio_encryption_key = { };
        composio_jwt_secret = { };
        google_workspace_client_id = { };
        google_workspace_client_secret = { };
        google_places_api_key = { };
        # Root-owned 0400; onedrive-sync injects it via LoadCredential.
        onedrive_rclone_config = { };
        browserless_api_token = { };
        ha_token = { };
        ha_url = { };
        telegram_admin_id = { };
        cloudflare_dns_api_token = { };
        xai_api_key = { };
        zeroentropy_api_key = { };
        firecrawl_api_key = { };
        filebrowser_password = { }; # legacy (filebrowser container commented out)
        adguard_password = { }; # AdGuard UI (admin), hashed at start
        # Arr / RDT-Client (also declared with modes in services/arr-suite.nix)
        torbox_api_key = { };
        rdtclient_username = { };
        rdtclient_password = { };
        crowdsec_bouncer_api_key = { };
        clawhub_token = { };
        x_api_key = { };
        x_api_secret = { };
        x_access_token = { };
        x_access_secret = { };
        x_bearer_token = { };
        github_pat = { };
        btc_wallet_key = { };
        # ElevenLabs TTS for Hermes WebUI (and agent when it uses the same env).
        elevenlabs_api_key = { };
        # Native DeepSeek API key → DEEPSEEK_API_KEY in /run/hermes.env.
        deepseek_api_key = { };
        # Hermes Desktop session token → HERMES_DASHBOARD_SESSION_TOKEN.
        hermes_dashboard_session_token = { };
        # Hermes API server → API_SERVER_KEY in /run/hermes.env (WebUI gateway probe).
        hermes_api_server_key = { };
        composio_api_key = { };
        # Banking MCP (not in hermesEnv). mcp-proxy / obi-mcp-http LoadCredential.
        obi_api_key = { };
        obi_private_key = { };
        obi_base_url = { };
        banksync_api_key = { };
        # Archimedes GBrain OAuth client. The renewal timer mints
        # GBRAIN_TOKEN from these. Not in hermesEnv.
        archimedes_gbrain_client_id = { };
        archimedes_gbrain_client_secret = { };
      }
      # GBrain owner bootstrap token → gbrain-mcp-http only
      # (modules/gbrain-sources.nix). Optional; see hasGbrainAdminBootstrap.
      (lib.mkIf hasGbrainAdminBootstrap {
        gbrain_admin_bootstrap_token = { };
      })
      (lib.mkIf (settings.enableRouter or false) {
        wifi_ap_password = { };
      })
      # cloudflared uses DynamicUser + LoadCredential; root-owned secret is fine.
      # Declared when settings.cloudflareTunnelId is set (see services/cloudflared.nix).
      (lib.mkIf wifiEnabled {
        wifi_psk = { };
      })
    ];

    templates = lib.mkMerge [
      {
        hermesEnv = {
          owner = "hermes";
          group = "hermes";
          mode = "0640";
          path = "/run/hermes.env";
          # Secrets land in ${stateDir}/.hermes/.env at activation.
          content = lib.concatStringsSep "\n" (
            (lib.mapAttrsToList (
              envVar: sopsKey: "${envVar}=${config.sops.placeholder.${sopsKey}}"
            ) hermesSecrets)
            ++ [
              "API_SERVER_ENABLED=true"
              "API_SERVER_HOST=127.0.0.1"
              "API_SERVER_PORT=8642"
            ]
          );
        };
      }
      (lib.mkIf hasGbrainAdminBootstrap {
        # Root-owned 0400: PID 1 reads EnvironmentFile before dropping to
        # User=hermes, so the serve user never needs to read the file.
        gbrainAdminEnv = {
          owner = "root";
          group = "root";
          mode = "0400";
          path = "/run/gbrain-admin.env";
          content = "GBRAIN_ADMIN_BOOTSTRAP_TOKEN=${
            config.sops.placeholder.gbrain_admin_bootstrap_token
          }\n";
        };
      })
      (lib.mkIf wifiEnabled {
        wifiEnv = {
          owner = "root";
          group = "root";
          mode = "0400";
          path = "/run/wifi.env";
          content = "WIFI_PSK=${config.sops.placeholder."wifi_psk"}";
        };
      })
    ];
  };
}
