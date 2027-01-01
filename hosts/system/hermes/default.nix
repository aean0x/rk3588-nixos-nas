# Hermes Agent — hermes-pnp consumer.
# RAM/CPU caps, admin socket, sudo CLI, quiet-hour RSS reclaim: ./runtime.nix
# Site extras (Composio, BankSync, open-banking, OpenAccountants,
# PolicyLayer, OneDrive, idealo): ./modules/
{
  config,
  pkgs,
  settings,
  inputs,
  ...
}:
let
  webuiPort = 8787;
  webuiHost = "archimedes.${settings.domain}";
  apiServerPort = 8642;
  apiServerHost = "hermes-api.${settings.domain}";
in
{
  imports = [
    inputs.hermes-pnp.nixosModules.default
    ./runtime.nix
    ./modules/composio.nix
    ./modules/banksync.nix
    ./modules/open-banking.nix
    ./modules/openaccountants.nix
    ./modules/onedrive.nix
    ./modules/policylayer.nix
    ./modules/idealo.nix
    ./modules/webui-extensions.nix
    ./modules/gbrain-maintenance.nix
    ./modules/gbrain-token-renew.nix
  ];

  services.hermesPnP = {
    enable = true;
    environmentFiles = [ config.sops.templates.hermesEnv.path ];

    # One workspace for gateway (terminal.cwd) + WebUI; stateDir root
    # remaps to /data in the OCI jails (whole-tree view). OneDrive still
    # lands in ${stateDir}/workspace/onedrive.
    workspace = "${config.services.hermes-agent.stateDir}";

    container.enable = true;

    browser.package = pkgs.brave;
    browser.gate.publicUrl = "https://browser.${settings.domain}/";
    browser.maxTabs = 3;
    # Build-time auth import from a local browser profile (hermes-pnp
    # browser.profileImport). Source must exist on the BUILD machine;
    # absolute-path reads are impure, so switch with --impure:
    #   nixos-rebuild switch --impure
    # Seeds the sticky profile once (cookies/logins/prefs), then the
    # gate takes over. Keep off unless a profile exists to import.
    # browser.profileImport = {
    #   enable = true;
    #   source = "/home/alice/.config/BraveSoftware/Brave-Browser";
    #   # profileName = "Default"; # profile dir inside source
    #   # overwrite = false;
    # };

    # Single primary: models.default seeds session, cron, and delegation.
    # modelPicker.enable = false strips the plugin even if listed, sets
    # context.engine = compressor, and would copy models.default into
    # fallback_model — override that on hermes-agent.settings below.
    modelPicker.enable = false;
    # Both lanes run the same DeepSeek-flash class on Fireworks: 1M
    # context, key in hermesEnv as FIREWORKS_API_KEY. models.auxiliary
    # seeds every official auxiliary task slot (title_generation,
    # compression, approval, …).
    models.default = {
      provider = "fireworks";
      model = "accounts/fireworks/models/deepseek-v4p1-flash";
    };
    models.auxiliary = {
      provider = "fireworks";
      model = "accounts/fireworks/models/deepseek-v4p1-flash";
    };

    plugins = [
      "tool-call-coherency"
      "secret-handoff"
      "git-hook"
      # One session at a time on the shared CDP engine. Without this, each
      # concurrent WebUI/cron/kanban browser turn adds its own tab set and
      # the 1g cage OOM-kills Brave (hermes-pnp #103).
      "browser-lease"
      # Names the gate-clean shape on an unattended approvals refusal, so a job
      # that preloads no skill still learns it (hermes-pnp #113).
      "refusal-advice"
    ];

    # Official catalog platform plugin. Upstream moved Home Assistant out of
    # core, and security.allow_lazy_installs = false stops the left-core
    # migration from fetching it, so the platform (and its ha_* toolset) stays
    # off and the event filter in platforms.homeassistant.extra has nothing to
    # deliver. Install it from the catalog here. hermes-pnp's mkDefault list is
    # git-hook, secret-handoff and gbrain-retrieval-reflex, so an explicit list
    # must carry all four.
    catalogInstall = [
      "git-hook"
      "secret-handoff"
      "gbrain-retrieval-reflex"
      "homeassistant"
    ];

    toolbox.extraPackages = [ pkgs.sops ];

    mcpProxy.enable = true;
    hmc.enable = true;
    gbrain.enable = true;
    # Pin matches the 2026-09-16 re-embed (ZeroEntropy zembed-1 @2560 →
    # Voyage-4 @1024). Env override wins at query time, so this must not
    # land against a still-2560 column. File plane is ~/.gbrain/config.json.
    gbrain.embeddingModel = "openrouter:voyageai/voyage-4";
    gbrain.embeddingDimensions = 1024;
    gbrain.publicUrl = settings.gbrainPublicUrl;
  };

  # Env outranks the ~/.gbrain/config.json pin, so both the serve and the
  # window run the same non-thinking chat/expansion model.
  systemd.services.gbrain-mcp-http.environment = {
    GBRAIN_CHAT_MODEL = settings.gbrainChatModel;
    GBRAIN_EXPANSION_MODEL = settings.gbrainChatModel;
  };

  services.hermes-agent = {
    enable = true;

    container.hostUsers = [ settings.adminUser ];

    addToSystemPackages = true;

    extraDependencyGroups = [
      "messaging"
      "firecrawl"
    ];

    settings = {
      stt = {
        provider = "openai";
        model = "whisper-1";
      };

      tts = {
        provider = "elevenlabs";
        elevenlabs = {
          voice_id = "DfE5EkknFF950NR6OMui";
          model_id = "eleven_flash_v2_5";
        };
      };

      # "all" expands to every toolset, but the kanban toolset is
      # runtime-gated on the literal "kanban" entry in toolsets (see
      # tools/kanban_tools.py _profile_has_kanban_toolset), so it must be
      # listed explicitly to give the default profile orchestrator access.
      toolsets = [ "all" "kanban" ];

      # Preference: long builds. Upstream default is 180s.
      terminal.timeout = 300;

      # Preference: 8 GiB jail. Upstream default is 10.
      delegation.max_concurrent_children = 5;

      # Absolute compaction cap for every model; the composer seeds per-model
      # ratios (`models.<name>.compression_ratio` -> `model_thresholds`) but a
      # ratio cannot express this one. The fallback (grok-4.6) has a 500k
      # window, under Hermes' 512k small-context floor, so its ratio is raised
      # to >= 0.75 -> a 375k trigger; xAI doubles every rate for the whole
      # request once a prompt reaches 200k tokens, so the cap is the only knob
      # that holds the fallback under the cliff (200000 / 500000 = 0.40, below
      # the floor a ratio can reach). It also holds the primary at 200k: its
      # 0.26 ratio alone resolves to 260k on the 1M window.
      compression.threshold_tokens = 200000;

      # Kanban dispatch spawns one worker process per card (~240 MiB resident
      # each). The dispatcher's memory-derived cap reads the HOST's MemTotal
      # (7642 MiB / 512 MiB per worker, clamped to 8), so the cap has to be held
      # down here as well: at --memory=1g two workers alone reached the cgroup
      # ceiling with swap disabled, and the memcg then throttles TCP socket
      # buffers, so every MCP client at once (gbrain, banksync,
      # composio, robinhood, policylayer) missed its 30 s keepalive deadline.
      # The jail cap is 2g in runtime.nix (2026-09-20), and the cron side keeps
      # one agent in the 06:00-07:00 window
      # (skill feng-scheduled-ops -> references/cron-job-catalog.md).
      kanban.max_in_progress = 2;

      # /data is a git worktree holding 312,622 .py files with no pyright project
      # marker, so every write paid a pyright rooted there (~300-500 MB per client
      # process inside the 2 GiB jail) and still timed out its 5 s diagnostics
      # budget. Code repos under /home/hermes/src keep their language servers.
      lsp.exclude_roots = [ "/data" ];

      # A card created from a gateway session otherwise auto-subscribes the
      # originating chat, so every routine completion wakes a chat session.
      # Silent is the default; subscribe a card explicitly when a ping carries
      # information.
      kanban.auto_subscribe_on_create = false;

      # Triage is also where the block-loop circuit breaker parks a card that
      # needs a human (kanban_db._route_block returns status 'triage', event
      # 'block_loop_detected', at BLOCK_RECURRENCE_LIMIT), but the auto-decompose
      # watcher cannot tell that card from one awaiting specification:
      # kanban_watchers_dispatcher.auto_decompose_tick takes
      # kanban_decompose.list_triage_ids() with no filter, and
      # kanban_specify._load_triage_task admits a task on `status == 'triage'`
      # alone — nothing reads block_kind, block_recurrences or the newest event.
      # It then promotes triage -> todo (specify_triage_task), so the card is
      # back in the dispatch pool within one tick and needing a human becomes
      # the condition that relaunches it: t_351db4db ran 243/244/245 (~45 min)
      # re-proving the same missing idealo account, and the recurrence counter
      # never decays (2 -> 3 -> 4), so every later block of that kind routes
      # straight back to triage. The only escape a worker finds is to re-kind the
      # block, which destroys the escalation signal.
      # No card on this board is ever created into triage deliberately (193
      # created events: ready/todo/blocked only), so auto-decompose has no other
      # job here. Trade-off: a triage card now waits for a human/dashboard
      # Specify instead of being auto-fleshed. Re-enable once upstream skips a
      # triage card whose newest block event is block_loop_detected.
      kanban.auto_decompose = false;

      cron.wrap_response = false;

      # Telegram DM topics (the bot has Threaded Mode on). Cron targets these by
      # thread_id directly, so this block is for gateway awareness only: topic
      # names, the reply-anchor fallback, and per-topic skill binding. The thread
      # ids are Telegram-side state; if the pair is ever re-created the ids
      # change and this block must follow.
      platforms.telegram.extra.dm_topics = [
        {
          chat_id = 7565307130;
          topics = [
            { name = "Updates"; thread_id = 8417; }
            { name = "Feeds"; thread_id = 8408; }
            { name = "Alerts"; thread_id = 8410; }
          ];
        }
      ];

      # Home Assistant gateway platform. HASS_TOKEN (sops hermesEnv) is what turns
      # the adapter on, and its event filter is closed by default: with no
      # watch_domains / watch_entities / watch_all it connects on every gateway
      # start and drops 100% of state_changed events (gateway.log carries one
      # "No watch_domains" warning per connect, 235 of them; see
      # docs/user-guide/messaging/homeassistant).
      # Measured state changes 2026-10-18..25 (/api/history) decided the surface:
      # person.* 3.8/day and binary_sensor.solar_battery_grid 0.3/day are the only
      # event-shaped, action-carrying signals in this install. Rejected on volume
      # or emptiness: sensor.energy_meter_power 27834/day,
      # sensor.solar_battery_battery_power 957/day, media_player 526/day (mostly
      # living_room_tv flapping while unavailable), cover 9.9/day (two hand-moved
      # shutters, nothing consumes the position), todo.shopping_list 0 (empty; the
      # household shops on Trello). No climate, alarm_control_panel or lock entity
      # exists here at all, so the docs' starter set is empty for this house.
      # Each delivered event costs a full agent turn plus a Home Assistant
      # persistent notification, so the surface stays at event-shaped state and
      # telemetry is read on demand through the ha_* tools. cooldown_seconds 300
      # collapses a device-tracker flap (default 30).
      platforms.homeassistant.extra = {
        watch_domains = [ "person" ];
        watch_entities = [ "binary_sensor.solar_battery_grid" ];
        cooldown_seconds = 300;
      };

      # Permanent. <= 0 disables the threaded hook path, so hooks run on the
      # caller thread; refusal-advice requires that (its transform_tool_result
      # does pure string work on one result, and hook work that can block
      # belongs in a plugin of its own: hermes-pnp plugins/refusal-advice). The
      # upstream bounded-hook latch fix (#98385, #104763) is already in the
      # pinned hermes-agent and does NOT retire this key. Caller-thread
      # execution stays safe because every hook in this profile is self-bounded:
      # git-hook subprocesses carry GIT_HOOK_* timeouts, the gbrain hooks are
      # local IO or urllib with a socket timeout, refusal-advice is a string
      # concat.
      plugins.hook_callback_timeout = 0;

      security = {
        allow_lazy_installs = false;
        allow_private_urls = true;
      };

      web = {
        search_backend = "xai";
        # Extract is keyless: the firecrawl account is out of credits (402 on
        # every scrape) and its anonymous keyless endpoint answers 403. The
        # keyless rescue ring advances only on rate-limit-shaped errors, so a
        # firecrawl hop stops the walk; pin its free endpoint out of the ring
        # and serve extract from tavily's opt-in keyless route, with exa,
        # parallel and keenable left as ring failover.
        extract_backend = "tavily";
        provider_tier.firecrawl = "paid";
      };

      timezone = settings.timeZone;

      # Upstream fallback. PnP would seed models.default (flash) here
      # with the router off; last writer wins (do not mkDefault).
      # Moved off xai-oauth / grok-4.6 on 2026-12-25: xAI answers HTTP 402
      # (personal-team spending limit), so the fallback could not fire.
      fallback_model = {
        provider = "fireworks";
        model = "accounts/fireworks/models/deepseek-v4p1-flash-1214";
      };

      # Auxiliary falls back to OpenRouter when Fireworks is down. Schema
      # default is a paid SKU; keep fallbacks on :free (live hygiene
      # 2026-09-02). Nested merge with composer slot seeds.
      #
      # approval is pinned OFF the session provider. The guardian gates every
      # flagged command and fails closed, and the aux recovery ladder has no
      # 5xx rung: `_FALLBACK_REASONS` in agent/auxiliary_client.py names auth,
      # payment, rate-limit, model-incompatible, invalid-response, timeout and
      # connection errors, so a DeepSeek 503 raises out of the ladder (the
      # built-in same-provider retry only re-hits DeepSeek) and
      # tools/approval_smart.py turns that into "escalate", i.e. a 300 s human
      # wait per gated command. Pinning the guardian to the declared
      # fallback_model decorrelates it from a DeepSeek burst; reasoning_effort
      # stays none so a 16-token verdict cannot be spent on hidden reasoning.
      #
      # hermes-pnp's models.nix seeds ALL auxiliary slots from
      # `models.auxiliary` on every activation, so the merge rewrites this slot
      # even when the running build's tree carries no approval block at all: a
      # deploy of a tree that predates it re-seeds deepseek-flash over a
      # hand-edited config.yaml and the guardian silently loses its 5xx-free
      # provider. Keep the block, and keep the alignment check green (it
      # asserts this pin by extracting the block, not by a stray provider
      # mention elsewhere in the file).
      auxiliary = {
        free_only = true;
        openrouter_model = "nvidia/nemotron-3-ultra-550b-a55b:free";
        # Kept as an explicit pin so the per-activation seed is visible and
        # asserted, but on Fireworks: the later local move put every auxiliary
        # slot on fireworks / deepseek-v4p1-flash (live config.yaml agrees),
        # and xai-oauth is spending-limited (HTTP 402, 2026-12-24).
        approval = {
          provider = "fireworks";
          model = "accounts/fireworks/models/deepseek-v4p1-flash";
          reasoning_effort = "none";
        };
      };

      agent = {
        api_max_retries = 8;
        disabled_toolsets = [
          "video"
          "video_gen"
          "spotify"
          "yuanbao"
          "computer_use"
        ];
      };
    };
  };

  # WebUI: LAN Caddy + Cloudflare Tunnel. hermes.<domain> is a LAN/Tailscale
  # alias to the same WebUI (no extra backend). hermes-api.<domain>: LAN/Tailscale
  # → api_server :8642 (no tunnel). Browser gate: LAN/Tailscale, no tunnel.
  # Do not set hermesPnP.desktop.enable: it mkForces the agent jail off
  # and asserts container.enable is false. Official `hermes serve` /
  # backend.mode cannot run beside the jail — host `hermes` is a docker
  # CLI router, and the gateway already lives in hermes-agent.
  services.caddy.proxyServices."${webuiHost}" = webuiPort;
  services.caddy.proxyServices."hermes.${settings.domain}" = webuiPort;
  services.caddy.proxyServices."browser.${settings.domain}" = 4848;
  services.caddy.proxyServices."${apiServerHost}" = apiServerPort;
  # Intentionally omitted (Cloudflare Tunnel module is disabled):
  #   services.cloudflareTunnel.proxyServices."${apiServerHost}" = …;
  #   services.cloudflareTunnel.proxyServices."${webuiHost}" = webuiPort;
}
