---
name: rocknas-modules
description: Add a sops secret, native service, or Docker container to the rk3588 NixOS flake. Use when wiring a new module or a new secret key.
---

# rocknas modules

Patterns live in `AGENTS.md`. This is the edit procedure. `git add` before any flake eval (skill `rocknas-deploy`).

## Add a secret

1. Add the key under `secrets/sops.nix`. Use `lib.mkIf` when the secret is conditional.
2. Add a placeholder to `secrets.yaml.example`.
3. `./secrets/decrypt`, edit, `./secrets/encrypt`.
4. Read it as `config.sops.secrets."<key>".path`.
5. Deploy with `./deploy remote-test` first.

Do not put secret values in Nix or JSON. `mcpServers` may reference env vars only.

Docker containers that need sops use a oneshot before the container:

1. Read the sops path.
2. Write `/run/<name>.env` mode `600` or `640`.
3. Point the container at `environmentFiles = [ "/run/<name>.env" ]`.

Hermes is the exception. `hermes-agent-setup` plus activation write `/run/hermes.env`. Which keys must stay out of that file is `hosts/rocknas/hermes/AGENTS.md`. The inventory is local skill `rocknas-site`.

## Enable a native service

1. Uncomment the import in `hosts/rocknas/services.nix`.
2. Confirm the module's `config.sops.secrets.*` keys exist.
3. Commit, push, `./deploy remote-test`.

## Add a Docker container

1. New module in `modules/containers/`.
2. Declare `virtualisation.oci-containers.containers.<name>`.
3. Open firewall ports in that same module.
4. Import the module from `hosts/rocknas/containers.nix`.

`containerNames`, `uniqueImages`, the exec wrapper, and the Sunday `refresh-containers` timer pick the container up. Do not add those by hand.

`modules/containers/engine.nix` is only the engine, the prune, and that timer. Container bodies stay in their modules, and each host chooses its set in `hosts/<host>/containers.nix`.

## Add a native service module

1. New file in `modules/services/`.
2. Use `services.<name>.enable`.
3. Read sops paths via `config.sops.secrets.*`.
4. Import it from `hosts/rocknas/services.nix`.

## Do not

- No activation `rm -f`, `mkForce false` tombstone, or oneshot whose only job is to delete a renamed file. SSH once and delete it. Nix declares the ongoing system.
- The Hermes activation merge never deletes a `settings` key. A retired key survives in `/var/lib/hermes/.hermes/config.yaml`. Remove it once with `scripts/oneshot/prune-hermes-config-keys.sh` (dry-run first), not with Nix.
