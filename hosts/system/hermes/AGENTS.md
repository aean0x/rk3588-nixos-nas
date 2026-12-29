# Hermes Agent

`default.nix` is the hermes-pnp consumer: `services.hermesPnP`, official `services.hermes-agent` settings, and the public edge. RAM caps, `hermes-admin`, and the quiet-hour RSS reclaim live in `runtime.nix`.

Site numbers and day-2 commands (model pins, RAM table, secret inventory, bootstrap, GBrain window, browser gate) are the local skill `rocknas-site`. Human first-boot list: `BOOTSTRAP.md`. Deploy commands: skill `rocknas-deploy`.

## Layout

```
hosts/system/hermes/
├── default.nix          # hermesPnP + official settings + Caddy/tunnel
├── runtime.nix          # RAM caps + hermes-admin + sudo CLI + reclaim timer
├── modules/
│   ├── composio.nix         # hermesPnP.mcpProxy.backends.composio
│   ├── banksync.nix         # mcp-proxy → mcp.banksync.io (X-API-Key)
│   ├── open-banking.nix     # loopback obi-mcp-http + mcp-proxy
│   ├── openaccountants.nix  # mcp-proxy → openaccountants.com (no auth)
│   ├── policylayer.nix      # direct HTTP PolicyLayer registry
│   ├── idealo.nix           # idealo price comparison (OAuth)
│   ├── gbrain-maintenance.nix # daily sole-writer sync, extract, atom drain
│   └── onedrive.nix
├── scripts/             # clean-hermes-state
└── BOOTSTRAP.md
```

Site git author is `settings.programs.git` (wired in `hosts/system/default.nix`). The github.com PAT helper is hermes-pnp.

## Runtime shape

- Official `hermes-agent` container (`ubuntu:24.04`, host net). State `/var/lib/hermes` (`/data` in the jail). Default workspace is the stateDir root (`/data`) so WebUI and gateway cwd see `home/`, `skills/`, `plugins/`, and `workspace/`. OneDrive still copies into `workspace/onedrive`.
- WebUI and browser are hermes-pnp OCI jails (`/var/lib/hermes-oci/<name>`).
- Admin is `hermes-admin` on `/run/hermes-admin` (`admin.enable`): status, restart, reset-failed, read-only `stats` of allowlisted units. Not sudo. Not `docker.sock`.
- Model policy is `default.nix`. `modelPicker.enable = false`, so session, cron, and delegation follow `models.default`. Do not set `model.context_length` (it stamps every model). The grok cliff is `compression.threshold_tokens`, not a ratio. Do not pin `agent.max_turns`. Do not set `hermesPnP.desktop.enable` while the agent jail is on.
- Do not add a host `hermes-serve` unit. Container-mode `hermes` docker-routes, and official `backend.mode` is blocked while the jail is on.
- No declarative SOUL.md.
- Edges are Caddy `proxyServices` on the consumer. The WebUI hostname is the only Hermes name on the Cloudflare tunnel. API (`:8642`) and the browser gate (`:4848`) are LAN/Tailscale only. The gateway (Telegram, cron, `api_server`) is the `hermes-agent` jail.
- mcp-proxy is enabled in `default.nix`. Backends live in `modules/`. BankSync injects `X-API-Key` and is not in the hermes env. open-banking.io is `obi-mcp-http` with LoadCredential (no `OBI_*` in the hermes env) in front of mcp-proxy. PolicyLayer is direct HTTP, no proxy. OpenAccountants is mcp-proxy with no auth.
- The obi sidecar uses nixpkgs CPython (`uvx --python`). A uv-managed CPython hits the NixOS musl stub-ld. `ExecPaths` covers the state dir. `ProtectSystem=strict` would otherwise noexec the tree, and the cryptography `.so` cannot mmap.

## Resource limits

Hermes is tertiary to AdGuard and HA. Prefer killing Hermes over DNS or Home Assistant. Current numbers are skill `rocknas-site` and `runtime.nix`.

Agent RAM is `services.hermes-agent.container.extraOptions`. Do not `mkForce` that list to set RAM. WebUI and browser use `container.memory` / `memorySwap` / `cpus` / `oomScoreAdj`.

`--memory-swap` equal to `--memory` becomes a zero swap request. The systemd cgroup v2 driver skips a zero write and leaves swap unlimited. The declared swap total is memory + 32 MiB. Move both together. Do not add `MemoryHigh` on the jail. Do not set browser `shmSize` (`--disable-dev-shm-usage` already puts shm on `/tmp`).

`hermes-agent-reclaim.timer` restarts the jail in the quiet hour when the gateway heartbeat RSS crosses its threshold. `Persistent = false`. A missed window must not restart the jail mid-morning.

Host swap is `partitions.nix`. Pumpkin's RAM cap is `services/pumpkin.nix`. Heavy Nix eval and build stay on the workstation.

## Nix vs Hermes custody

| Nix owns | Hermes owns |
|---|---|
| Module enablement, ports, Caddy/tunnel, secrets wiring | SOUL / persona, USER.md, MEMORY.md body |
| Model routing, `compression.threshold_tokens` | Brain pages, thin MEMORY working notes |
| MCP declarations, `extraDependencyGroups` | Day-to-day `put_page` / `query` |
| Plugin code in hermes-pnp | Cron prompts, gbrain CLI version |
| Toolbox PATH, browser CDP | Cookies, OAuth tokens, ad-hoc apt/pip |

Do not bake operational content into the flake. Do not put environment policy only in agent memory.

## GBrain

`hermesPnP.gbrain.enable` starts `gbrain-mcp-http` (`gbrain serve --http` on `:3131`) and sets the MCP URL plus `Authorization: Bearer ${GBRAIN_TOKEN}` (env-ref, expanded from `$HERMES_HOME/.env`).

- CLI is bun-global under the hermes HOME. Host Bun is nixpkgs. The upstream bun binary cannot exec on NixOS (stub-ld). The locked nixpkgs bun is below the gbrain floor, so `flake.nix` overlays `pkgs.bun` from `nixpkgs-bun`.
- `gbrain-maintenance.timer` is the auto-upgrade and the sole PGLite writer. It stops the serve, runs the window, and starts the serve. The window releases a pre-activation claim (classic mode only), then walks `sources list` and gives every registered source its own `sync --no-pull` and `dream --source <id>`; the default source gets the full cycle that stamps `last_full_cycle_at`, a named non-default source gets only the deterministic freshness phases. Without coverage of every source, the untouched one keeps its old stamp and `sync_freshness` fails at 72 h. Sync never pulls: each checkout is the only writer on this host, and the private `gbrain-work` remote rejects this unit's credential, so a pull only marks the run partial without moving the anchor. Remote changes come from an explicit `gbrain sources refresh`. `Persistent = false`. Do not set `self_upgrade.mode=auto`. Do not `gbrain autopilot --install`. On PGLite that daemon holds the lock all day and the serve cannot start.
- The embedding pin is `gbrain.embeddingModel` / `embeddingDimensions` on the unit. Re-pointing vectors is `gbrain migrate embeddings` with the serve stopped, then the Nix pin. Never the pin first.
- Never shell `gbrain` from the agent jail while the serve is up. PGLite has one writer. The jail does not share the serve PID namespace. The host window is `gbrain-maintenance.service`.
- Hygiene is MCP only, or Hermes cron via MCP.
- Protocol source of truth: GBrain page `ops/gbrain-protocol`. Operator doc: hermes-pnp `docs/gbrain.md`.

```
Telegram / chat / webui → hermes-agent ── MCP HTTP ──► gbrain-mcp-http
                              MEMORY (working)           gbrain serve (sole writer)
                              retrieval-reflex + memory-flush
```

## Secrets wiring

Classes only. The key inventory is skill `rocknas-site`.

- `hermesEnv` in `secrets/sops.nix` renders `/run/hermes.env`.
- `MCP_PROXY_TOKEN` is not sops. hermes-pnp merges `/var/lib/mcp-proxy/client.env` into `$HERMES_HOME/.env`. Do not add it to `hermesEnv`. A rebuild would desync it from `client.token`.
- Banking keys stay off `hermesEnv`. BankSync is mcp-proxy. open-banking.io is LoadCredential on `obi-mcp-http`.
- `GBRAIN_TOKEN` is not sops. Do not add the bearer to `hermesEnv`.
- `API_SERVER_KEY` is in `hermesEnv` for the loopback `api_server`. The consumer does not redeclare `API_SERVER_*`.

## Gotchas

- The container is `--network=host`. There is no docker `-p`.
- `messaging` and `firecrawl` must be in `extraDependencyGroups`.
- Home Assistant tools read `HASS_*`, not `HA_*`.
- Do not raise Hermes or browser caps without revisiting HA and AdGuard headroom.
- No Nix one-shots for retired files.
- Activation deep-merges `settings` into `config.yaml` and never deletes. A retired model id keeps its `compression.model_thresholds` entry. Prune those keys once with `scripts/oneshot/prune-hermes-config-keys.sh`.
