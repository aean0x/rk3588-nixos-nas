_Maintained by aean (`aean0x`). A headless NixOS flake for the ROCK 5 ITX board and companion machines: `flake-parts` structure, per-host and per-user modules, shared service and container modules, SOPS secrets, remote USB/PXE installation, and AI agent orchestration._

# rk3588-nixos-nas

A modular NixOS flake built on `flake-parts` for running a headless ROCK 5 ITX NAS (`rocknas`) and easily adding additional hosts or users.

## Repository Layout

```
.
├── flake.nix                         # Flake inputs + flake-parts entrypoint
├── flake/                            # Flake-parts wiring
│   ├── default.nix                   # Supported systems, shared args, imports
│   ├── overlays.nix                  # Shared nixpkgs overlays (stable, bun, ncdu)
│   ├── hosts.nix                     # mkHost & mkInstallers helpers, nixosConfigurations, nixosModules
│   ├── packages.nix                  # Workstation installer packages (.#iso, .#netboot)
│   └── devshell.nix                  # Workstation dev shell (nix develop)
├── settings.nix                      # Eval-time site configuration (sole copy of live values)
├── shell.nix                         # Legacy nix-shell wrapper
├── deploy                            # Remote management CLI (sources scripts/common.sh)
├── hosts/                            # Per-host configurations
│   └── rocknas/                      # ROCK 5 ITX NAS host
│       ├── default.nix               # Host entrypoint (imports core, users, services, containers)
│       ├── hardware-configuration.nix
│       ├── partitions.nix            # Root/EFI mounts, swapfile, btrfs /media
│       ├── services.nix              # Enabled native service switchboard
│       ├── containers.nix            # Enabled Docker container switchboard
│       └── hermes/                   # Host Hermes Agent (hermes-pnp) consumer & modules
├── users/                            # Per-user configurations
│   └── admin/
│       ├── default.nix               # Installed-system admin user, groups, SSH keys, git config
│       └── installer.nix             # Installer-image admin user (fallback setup password)
├── modules/                          # Shared reusable NixOS modules (also exported as nixosModules)
│   ├── core/                         # base.nix, packages.nix, tasks.nix, installer.nix, device-scripts.nix
│   ├── services/                     # Native services (adguard, attic, caddy, cloudflared, cockpit, filesharing, pumpkin, router, tailscale, torbox-mount, …)
│   └── containers/                   # Docker engine (engine.nix) + container stacks (home-assistant, crowdsec, ersatztv, rdtclient, …)
├── secrets/                          # SOPS encrypted secrets (sops.nix, secrets.yaml, .sops.yaml, encrypt/decrypt)
└── scripts/                          # Workstation build, netboot, install, tunnel, and alignment check scripts
```

## Adding a Machine (Host)

1. **Create a host directory** under `hosts/<hostname>/`:
   - `hosts/<hostname>/hardware-configuration.nix` — hardware, kernel, and initrd modules for the machine.
   - `hosts/<hostname>/partitions.nix` — filesystems and swap for the machine.
   - `hosts/<hostname>/services.nix` — import desired modules from `../../modules/services/*`.
   - `hosts/<hostname>/containers.nix` — import `../../modules/containers/engine.nix` plus desired `../../modules/containers/*`.
   - `hosts/<hostname>/default.nix` — import the shared core modules (`../../modules/core/{base,packages,tasks}.nix`), host files (`./partitions.nix`, `./services.nix`, `./containers.nix`), and users (`../../users/admin`, etc.), plus any host-specific bootloader or hardware config.
   - Optional: `hosts/<hostname>/settings.nix` if the machine has its own eval-time settings attrset (hostname, network, timezone, architecture).

2. **Register the host in `flake/hosts.nix`**:
   ```nix
   flake.nixosConfigurations =
     {
       ${settings.hostName} = mkHost {
         hostDir = ../hosts/rocknas;
         hostSettings = settings;
       };
       my-new-host = mkHost {
         hostDir = ../hosts/my-new-host;
         hostSettings = import ../hosts/my-new-host/settings.nix;
         system = "x86_64-linux"; # or hostSettings.targetSystem
       };
     }
     // mkInstallers {
       hostDir = ../hosts/rocknas;
       hostSettings = settings;
     };
   ```
   Call `mkInstallers` for the new host too if you want `<hostname>-ISO` and `<hostname>-netboot` installer configurations.

3. **Stage and evaluate**:
   ```bash
   git add hosts/my-new-host flake/hosts.nix
   nix eval --raw .#nixosConfigurations.my-new-host.config.system.build.toplevel.drvPath
   ```

## Adding a User

1. **Create a user module** at `users/<username>/default.nix`:
   ```nix
   { config, ... }:
   {
     users.users.<username> = {
       isNormalUser = true;
       description = "<username>";
       hashedPasswordFile = config.sops.secrets.<username>_hashedPassword.path;
       extraGroups = [ "wheel" "media" ];
       openssh.authorizedKeys.keys = [
         "ssh-ed25519 AAAA... <username>@workstation"
       ];
     };
   }
   ```
   If the user has a SOPS password secret, declare `<username>_hashedPassword = { };` in `secrets/sops.nix` and add the hashed value via `./secrets/decrypt` and `./secrets/encrypt`.

2. **Import the user on target host(s)** in `hosts/<hostname>/default.nix`:
   ```nix
   imports = [
     # ...
     ../../users/admin
     ../../users/<username>
   ];
   ```

3. **Stage and evaluate**:
   ```bash
   git add users/<username> hosts/<hostname>/default.nix
   nix eval --raw .#nixosConfigurations.<hostname>.config.system.build.toplevel.drvPath
   ```

## Building and Evaluating

Flakes evaluate tracked files in the git index only — stage new or edited files with `git add` before running `nix eval` or `nix build`.

### Development Shell

```bash
nix develop        # flake devShells.default (age, sops, statix, dnsmasq, python3, …)
# or legacy:
nix-shell
```

### Inspect Flake Outputs

```bash
nix flake show --no-write-lock-file
```

### Evaluate Derivations (No Build or Activation)

```bash
# Installed host toplevel
nix eval --raw .#nixosConfigurations.rocknas.config.system.build.toplevel.drvPath

# Installer configurations
nix eval --raw .#nixosConfigurations.rocknas-ISO.config.system.build.toplevel.drvPath
nix eval --raw .#nixosConfigurations.rocknas-netboot.config.system.build.toplevel.drvPath

# Installer image packages (x86_64-linux workstation)
nix eval --raw .#packages.x86_64-linux.iso.drvPath
nix eval --raw .#packages.x86_64-linux.netboot.drvPath
```

### Build Locally (No Activation)

```bash
# Build system toplevel closure (requires aarch64 binfmt/qemu or remote aarch64 builder)
nix build .#nixosConfigurations.rocknas.config.system.build.toplevel

# Build cross-compiled USB ISO or PXE netboot artifacts on x86_64-linux
nix build .#iso
nix build .#netboot
```

### Lint and Structural Checks (CI Parity)

```bash
nix run nixpkgs#statix -- check .
bash scripts/check-alignment.sh
bash scripts/check-gbrain.sh
bash scripts/check-tools.sh
python3 modules/containers/ersatztv/cartoon-channel/test_scheduler.py
```

## Prerequisites

- Linux workstation with Nix (flakes enabled)
- `aarch64-linux` build support (`boot.binfmt.emulatedSystems = [ "aarch64-linux" ]` or remote builder) for live system builds; ISO and netboot cross-compile from `x86_64-linux`
- Git and an SSH key pair

## Initial Setup (Forking for Your Own Hardware)

1. **Fork and Clone**
   ```bash
   git clone https://github.com/YOUR_USERNAME/rk3588-nixos-nas.git
   cd rk3588-nixos-nas
   ```

2. **Generate SSH Key** (if needed)
   ```bash
   ssh-keygen -t ed25519 -C "you@example.com"
   cat ~/.ssh/id_ed25519.pub
   ```

3. **Configure Settings**

   Edit `settings.nix` (the single eval-time site config file):
   - `repoUrl` — Your fork (e.g., `"YOUR_USERNAME/rk3588-nixos-nas"`)
   - `hostName` — System hostname (e.g., `"rocknas"`)
   - `adminUser` — Admin username
   - `sshPubKeys` — Your SSH public key(s)
   - `network` — Static IP, prefix length, gateway, and DNS resolvers for your LAN
   - `domain` — Public domain for HTTPS subdomains (e.g., `"example.io"`)
   - `timeZone` — Your timezone

4. **Configure Secrets**

   Secrets are encrypted with SOPS (`age`) in `secrets/secrets.yaml`:
   ```bash
   cd secrets
   ./encrypt
   ```
   See `secrets/secrets.yaml.example` for required and per-service secret keys (`user_hashedPassword`, `tailscale_authKey`, service tokens). Each module references its secrets via `config.sops.secrets.*`.

## Bootloader Configuration (ROCK 5 ITX)

Flash EDK2 UEFI firmware before installing:

1. Download [rk3588_spl_loader_v1.15.113.bin](https://dl.radxa.com/rock5/sw/images/loader/rk3588_spl_loader_v1.15.113.bin) and the `rock-5-itx` image from [edk2-rk3588 releases](https://github.com/edk2-porting/edk2-rk3588/releases/).
2. Flash via `rkdeveloptool`:
   ```bash
   nix-shell -p rkdeveloptool
   sudo rkdeveloptool db rk3588_spl_loader_v1.15.113.bin
   sudo rkdeveloptool wl 0 rock-5-itx_UEFI_Release_vX.XX.X.img
   sudo rkdeveloptool rd
   ```
3. In UEFI settings (`Escape` at boot), navigate to `ACPI / Device Tree` and enable `Support DTB override & overlays`.

## Installation

Boot the installer via USB ISO (`./deploy build-iso`) or PXE netboot (`./deploy build-netboot` then `./deploy netboot`), then run:

```bash
./deploy install
```

This connects over SSH, partitions the target disk (512M EFI + ext4 root), copies the flake and SOPS age key, and runs `nixos-install --flake /mnt/etc/nixos#<hostName>`.

## System Management

Day-to-day remote operations run through `./deploy <command>` (workstation build + push is recommended for low-RAM SBCs):

- **Connection**: `ssh`, `help`
- **Workstation build/deploy**: `remote-build`, `remote-dry`, `remote-test`, `remote-switch`, `remote-boot`, `remote-upgrade`
- **On-device lifecycle**: `switch`, `upgrade`, `boot`, `try`, `rollback`, `cleanup`, `build-log`, `system-info`
- **Services & troubleshooting**: `hermes <cmd>`, `onedrive-sync`, `validate-gbrain`, `gbrain-setup`, `docker-ps`, `docker-stats`, `docker-restart`, `logs <container>`, `journal [unit]`, `<container> [cmd]`

## Services and Containers

- **Native services** live in `modules/services/` and are toggled per host in `hosts/<host>/services.nix` (Tailscale, Caddy DNS-01 HTTPS, AdGuard Home, Attic binary cache, Cockpit, Filesharing NFS+SMB, Pumpkin Minecraft, TorBox mount, optional Router / Cloudflare Tunnel).
- **Docker containers** live in `modules/containers/` with shared engine/refresh plumbing in `modules/containers/engine.nix`, toggled per host in `hosts/<host>/containers.nix` (Home Assistant + Matter + OTBR, CrowdSec, ErsatzTV LAN IPTV, RDT-Client).
- **Hermes Agent** consumer and site policy live in `hosts/rocknas/hermes/` (documented in `hosts/rocknas/hermes/AGENTS.md`).

### Exposing a Service (LAN + Public)

```nix
services.caddy.proxyServices."app.${settings.domain}" = 8080;            # LAN HTTPS (DNS-01)
services.cloudflareTunnel.proxyServices."app.${settings.domain}" = 8080; # Public HTTPS (CGNAT)
```

Bootstrap or resync Cloudflare Tunnel DNS records with `./scripts/setup-cloudflare-tunnel.sh`.
