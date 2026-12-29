---
name: rocknas-install
description: Install or netboot the rk3588 NixOS NAS from the workstation. Use for build-iso, build-netboot, PXE, ./deploy install, and the first-boot sops path.
---

# rocknas install

First boot only. Day-to-day updates are skill `rocknas-deploy` (`remote-test` / `remote-switch`), not a reinstall.

## Paths

1. USB: `./deploy build-iso`. The script can write the image to a USB disk.
2. PXE: `./deploy build-netboot`, then `./deploy netboot`.

Boot chain: dnsmasq (DHCP + TFTP) → `snp.efi` (iPXE) → HTTP (kernel + initrd).

PXE modes:

- LAN proxy. Workstation and device share a router. dnsmasq is a DHCP proxy.
- Direct cable. dnsmasq is the DHCP server on `192.168.100.0/24`.

After netboot, connect the device to the router so it has WAN. Then run `./deploy install`.

## Install

`./deploy install` SSHes in, partitions (GPT: 512M EFI + ext4 root), rsyncs the repo and the sops key, and runs `nixos-install` from the local flake.

- The installer uses DHCP. The installed system uses the static address in `settings.nix` (`useDHCP = false`).
- The sops key lands at `/var/lib/sops-nix/key.txt`.
- "password file not found" during `nixos-install` is normal. sops-nix materializes secrets on the first real boot, not during install.
- Reboot. The device is operational after that boot.

## ZFS pool

The installed system mounts `/media` with `nofail`. Create the pool once, on the device, after the disks are in:

```bash
zpool create -f -o ashift=12 -O compression=lz4 -O atime=off -O mountpoint=/media media mirror /dev/disk/by-id/<disk1> /dev/disk/by-id/<disk2>
```

## Secrets on a new machine

`secrets/encrypt` creates the age key when it is missing and handles a fork. `secrets/decrypt` opens the file for edit. `./deploy install` copies the key. Adding a key later is skill `rocknas-modules`.

## switch vs upgrade

- `switch` / `remote-switch` — latest config commit, existing `flake.lock` inputs.
- `upgrade` / `remote-upgrade` — same, plus updated flake inputs and container image refresh.
- Auto-upgrade, when `tasks.nix` is enabled, is Sunday 03:00 and also moves nixpkgs inputs.
