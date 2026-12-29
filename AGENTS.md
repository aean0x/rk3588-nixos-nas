# AGENTS.md

Architecture of this NixOS flake. Code and module facts live here.

Day-to-day procedures and their caveats are repo omp skills:

- `rocknas-deploy` — `./deploy`, builds, logs, commit identity
- `rocknas-install` — ISO, PXE, first `nixos-install`
- `rocknas-modules` — new secrets, services, containers

Rocknas site facts that are not flake operation (Hermes model pins, RAM numbers, secret inventory, bootstrap, day-2 ops) are the local skill `rocknas-site`.

## Layout

```
flake.nix                        # flake-parts entrypoint
├── flake/                       # flake-parts modules
│   ├── default.nix              # systems, shared args, module imports
│   ├── overlays.nix             # flake.overlays.default (stable, bun, ncdu)
│   ├── hosts.nix                # mkHost, mkInstallers, nixosConfigurations, nixosModules
│   ├── packages.nix             # perSystem iso + netboot packages
│   └── devshell.nix             # perSystem devShells.default
├── settings.nix                 # eval-time site config
├── deploy                       # command router (sources scripts/common.sh)
├── shell.nix                    # legacy nix-shell entrypoint
├── hosts/
│   └── rocknas/                 # Rock 5 ITX host
│       ├── default.nix          # host entrypoint (imports core, users, services, containers)
│       ├── hardware-configuration.nix
│       ├── partitions.nix       # label mounts, 8G swapfile, btrfs media
│       ├── services.nix         # uncomment an import to enable
│       ├── containers.nix       # enabled containers + container engine
│       └── hermes/              # hermes-pnp consumer
├── users/
│   └── admin/                   # admin user module (installed + installer profiles)
├── modules/
│   ├── core/                    # shared base, packages, tasks, installer, device-scripts
│   ├── services/                # reusable native NixOS service modules
│   └── containers/              # reusable Docker engine + container modules
├── scripts/                     # workstation build/install/check scripts
└── secrets/                     # sops
    ├── sops.nix
    ├── secrets.yaml
    ├── secrets.yaml.example
    ├── encrypt
    └── decrypt
```

`.omp/skills/` holds the omp procedures above. It is not a Hermes skill tree.

## Settings vs secrets

**settings.nix** is eval-time: `repoUrl`, `hostName`, `adminUser`, `setupPassword`, `programs.git`, `domain`, static `network`, `enableWifi` / `wifiSsid` (PSK is a secret), `hostSystem` / `targetSystem`, `kernelPackage` (`linuxPackages_7_3`), `cloudflareTunnelId`, `telegramDmTopics`. Service ports are `let` bindings in the service module. `adminUser` cannot move to sops.

**secrets/sops.nix** is activation-time. Names, owners, and `lib.mkIf` guards live there. The template is `secrets.yaml.example`. The Hermes inventory and the keys that must stay out of `hermesEnv` are local skill `rocknas-site` plus `hosts/rocknas/hermes/AGENTS.md`.

## Services

Docker for heavy stacks. Native NixOS for small, well-supported services.

| Service | Type | Module | Notes |
|---|---|---|---|
| Docker engine | Native | `modules/containers/engine.nix` | Auto-prune, one refresh timer |
| Home Assistant + Matter + OTBR | Docker | `modules/containers/home-assistant.nix` | Host network for mDNS/Thread |
| Files (NFS+SMB) | Native | `modules/services/filesharing.nix` | Guest drop zone `/media/Files/Share` |
| Hermes + GBrain | Module + container | `hosts/rocknas/hermes/` (hermes-pnp) | See `hosts/rocknas/hermes/AGENTS.md` |
| Tailscale | Native | `modules/services/tailscale.nix` | |
| AdGuard Home | Native | `modules/services/adguard.nix` | Port 53 + UI 3000. `resolved` off |
| Caddy | Native | `modules/services/caddy.nix` | Cloudflare DNS-01 |
| CrowdSec | Docker + native | `modules/containers/crowdsec.nix` | Engine in container, nftables bouncer native |
| Pumpkin | Native | `modules/services/pumpkin.nix` | Rust Minecraft. Java TCP 25565. LAN/Tailscale |
| Attic binary cache | Native | `modules/services/attic.nix` | Private cache for tailnet. `atticd` loopback `:8080`, Tailscale serve HTTPS `:8445`. Public pulls from cache `rocknas`; push needs a token. JWT secret `atticd_jwt_secret_base64`; public key in `hosts/rocknas/default.nix`. |

Disabled but present: Remote Desktop (XFCE + xrdp), Transmission, FileBrowser, Comet, Nixarr (`arr-suite.nix`).

`modules/containers/engine.nix` does not define containers. `containerNames` and `uniqueImages` are collected from imported modules in `hosts/rocknas/containers.nix`. `refresh-containers` (Sun 02:00) pulls every image and restarts every container.

### Networks

- Host network: HA, Matter, OTBR, the Hermes jail.
- Bridge: sandboxes the agent spawns. Hermes itself is not on the old multi-agent bridge.

### Env files

A oneshot before the container reads sops paths and writes `/run/<name>.env` (`0600`/`0640`). The container uses `environmentFiles`. Hermes is `/run/hermes.env` from `hermes-agent-setup` plus activation. Caddy is `/run/caddy.env`.

### Exec wrappers

`modules/core/device-scripts.nix` builds one wrapper per `virtualisation.oci-containers.containers` entry. `<name>` shells in. `<name> <cmd>` runs a command. `help` lists them. `deploy` forwards unknown commands over SSH.

## Hermes

Consumer is `hosts/rocknas/hermes/` (`default.nix`, `runtime.nix`, `modules/`). hermes-pnp owns the composer. This flake owns site policy.

- Jail: `hermesPnP.container.enable`, Ubuntu 24.04, host net, state `/var/lib/hermes`.
- No declarative SOUL.md.
- No host `hermes-serve` while the jail is on. Container-mode `hermes` docker-routes, and official `backend.mode` is blocked.
- Caps and the quiet-hour reclaim live in `runtime.nix`. Hermes is tertiary to AdGuard and HA.
- GBrain is the composer hook: loopback `gbrain serve`, MCP URL, `Bearer ${GBRAIN_TOKEN}` env-ref. The agent never shells `gbrain`. CLI setup is `./deploy gbrain-setup` (skill `rocknas-deploy`).
- github.com HTTPS PAT helper is hermes-pnp (fail-open when `GITHUB_TOKEN` is unset). Site git author is `settings.programs.git` (wired in `users/admin/default.nix`).
- Edges: WebUI is the tunneled name. API `:8642` and the browser gate `:4848` are LAN/Tailscale only.

Module map, custody split, and wiring classes: `hosts/rocknas/hermes/AGENTS.md`.

## Caddy

Admin API is off (`admin off`, `enableReload = false`). The Caddyfile is the config. Host-net jails share loopback, so `:2019` is not a boundary.

`services.caddy.proxyServices."<host>" = <port>` is HTTPS (Cloudflare DNS-01) and `reverse_proxy` to localhost. Clients outside the LAN get 403 unless the host is in `services.caddy.externalHosts`.

## ErsatzTV

Standalone Next `ghcr.io/ersatztv/next:v0.2.11`, no UI, no demo channels 10/11.
Channel 2 is `Cartoon Network Classic` (`tvg_id` `ersatztv.2`).

- Module: `modules/containers/ersatztv.nix`.
- Scheduler: `modules/containers/ersatztv/cartoon-channel/scheduler.py`
  (package `cartoon-channel`, Python + ffmpeg).
- Config installed to `/etc/cartoon-channel/`: `channel.json`,
  `catalogue.csv`, `music-blocklist.json`.
- State: `/var/lib/cartoon-channel/scheduler.sqlite3` (episodes, assets,
  slots/items, show cursors). Generated Next files:
  `/var/lib/cartoon-channel/next/` (`lineup.json`, `channels/2/channel.json`,
  `playout/`, `xmltv/`).
- Endpoints: `/channels.m3u`, `/xmltv.xml`, `/channel/2.m3u8` on port 8409.
  Caddy `tv.<domain>` proxies the same port; `/iptv/*` routes are gone.
- Services: `cartoon-channel-plan.timer` (boot +45s, every 5min) and
  `cartoon-channel-index.timer` (daily 04:00). `docker-ersatztv.service`
  requires and orders after `cartoon-channel-plan.service`.
- TorBox mount must use `--allow-other` because Next runs as uid/gid 1000.
- Commands: `cartoon-channel {fetch-assets,index,import-legacy,plan,show,status,validate,reset-cursor}`.
- Episode progress lives in scheduler show cursors, never block-item IDs.

## Cloudflare Tunnel

The uplink is CGNAT. Inbound 443 and orange-cloud-to-origin both fail. Public HTTPS is an outbound tunnel: browser → Cloudflare edge → cloudflared → `127.0.0.1:<port>`. That path skips Caddy.

```nix
services.cloudflareTunnel.proxyServices."<host>" = <port>;
```

Enable with `settings.cloudflareTunnelId` plus sops `cloudflared_tunnel_credentials`. The unit is DynamicUser + LoadCredential. The sops file is root-owned. Module: `modules/services/cloudflared.nix`. One-time bootstrap: `./scripts/setup-cloudflare-tunnel.sh` (token needs `Zone.DNS:Edit` and `Account.Cloudflare Tunnel:Edit`).

## ZFS

One pool at `/media`, `nofail` + `zfsutil`, `ashift=12`, `compression=lz4`, `atime=off`. Boot succeeds when the pool is absent. The create command is skill `rocknas-install`.

## Flake outputs

- `nixosConfigurations.${hostName}` — installed system (`mkHost` in `flake/hosts.nix`)
- `nixosConfigurations.${hostName}-ISO` / `-netboot` — installer (`mkInstallers` in `flake/hosts.nix`)
- `nixosModules.*` — shared reusable NixOS modules (`modules/core/*`, `modules/services/*`, `modules/containers/*`, `users/admin/*`)
- `overlays.default` — shared overlays (`flake/overlays.nix`)
- `packages.${hostSystem}.iso` / `.netboot` — workstation-built installer artifacts (`flake/packages.nix`)
- `devShells.${system}.default` — workstation dev shell (`flake/devshell.nix`)

ISO and netboot share `installerModules` (`hosts/rocknas/hardware-configuration.nix`, `modules/core/installer.nix` + `users/admin/installer.nix`, and cross-compilation config) inside `mkInstallers` in `flake/hosts.nix`.

## SSH resolution

`check_ssh` in `common.sh` sets `TARGET` and `SSH_OPTS` for the session:

1. `${ADMIN}@${HOST}.local` (mDNS), key auth
2. `${ADMIN}@${IP}` from settings, key auth
3. Prompt for an IP, key auth
4. Same candidates with password auth (fresh installer)

## Invariants

- Flakes evaluate the git index only. `git add` before any flake eval. Unstaged edits build as if they were not there.
- No Nix one-shots for leftover state. Do not add an activation `rm -f`, a `mkForce false` tombstone, or a oneshot whose only job is to delete a retired file. SSH once. Nix declares the ongoing system.
- The Hermes activation merge never deletes. `settings` deep-merge into `/var/lib/hermes/.hermes/config.yaml`, so a key an older seed wrote survives every later deploy. Prune once with `scripts/oneshot/prune-hermes-config-keys.sh` (dry-run first).
- ISO/netboot stay true-cross. Live `remote-*` userspace is qemu-native aarch64 (binfmt). The kernel is `pkgsCross` `CROSS_COMPILE`, not qemu-user. Kernel 7.x misses Hydra when `structuredExtraConfig` changes. That derivation ignores deploy `--cores` and uses `nproc`.
- Secrets materialize on first real boot, not during `nixos-install`.
- ZFS dataset mounts use `nofail`.
- `services.resolved.enable = false` in `modules/services/adguard.nix`. systemd-resolved cannot share port 53.
- Static image tags are not re-pulled on rebuild. `refresh-containers` does that.
- Persistent service state is `/var/lib`, including container volume sources.
- Hermes workspace `/var/lib/hermes/workspace` is owned by the hermes user. OneDrive sync and `hostUsers` in the hermes group are group-writable.
- When `net.ipv6.conf.all.forwarding = 1`, the kernel sets `accept_ra = 0`. Set `accept_ra = 2` after forwarding, from a unit that runs after `systemd-sysctl.service`.

Commit identity is skill `rocknas-deploy`. Commits use only `aean0x`.
