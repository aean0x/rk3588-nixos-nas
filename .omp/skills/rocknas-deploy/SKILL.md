---
name: rocknas-deploy
description: Deploy, build, and commit the rk3588-nixos-nas flake from the workstation. Use for ./deploy, remote-test, remote-switch, logs, Hermes CLI wrappers, and the aean0x commit identity.
---

# rocknas deploy

`./deploy` is the device interface. Prefer it over raw `ssh`, `scp`, or `docker`. Drive it yourself until the goal is done or a real blocker remains (missing secret value, physical USB, irreversible product choice). A long build is not a stop.

## Commit

Commits use only `aean0x <3682177+aean0x@users.noreply.github.com>`.

- That identity is this machine's `git config user.name` / `user.email`.
- Do not override `GIT_AUTHOR_*` or `GIT_COMMITTER_*`.
- Do not add a Claude, Copilot, or agent `Co-authored-by` trailer.
- Do not commit as a bot, `agent@local`, `hermes@local`, or `hermes@rocknas.local`.
- Check `git config user.name` before the first commit of a session.

## Which command

Flakes only see the git index. `git add` changed files before any `nix build`, `nixos-rebuild`, or `./deploy` that evaluates the flake. Unstaged edits are invisible.

| Goal | Command |
|---|---|
| Iterate, do not set the boot default | `./deploy remote-test` |
| Activate and set the boot default | `./deploy remote-switch` |
| Move flake inputs, then switch | `./deploy remote-upgrade` |
| Build only / dry-run | `./deploy remote-build` / `./deploy remote-dry` |
| Activate on next reboot | `./deploy remote-boot` |
| On-device rebuild (avoid; low RAM) | `switch` / `upgrade` / `try` |

`remote-test` does not set the boot default. A reboot returns the previous generation. `remote-upgrade` can rebuild the kernel. Build on the workstation. The NAS is ARM64 with little RAM.

Cap log pulls (`./deploy journal` `-n 100`, `./deploy logs` `--tail 100`).

## Device commands

`./deploy` with no args prints the list. Common ones:

- `ssh`, `help`, `journal [unit]`, `logs <container>`, `docker-ps`, `docker-stats`
- `hermes <cmd>` — official `hermes` as the hermes user (`doctor`, `chat`, `gateway`, …)
- `validate-gbrain`, `gbrain-setup`, `clean-hermes-state`, `onedrive-sync`
- `<container> [cmd]` — exec wrapper derived from `virtualisation.oci-containers.containers`. Unknown commands pass through SSH to the device wrappers.

`check_ssh` resolves the target once (`*.local`, then the static IP, then a prompt; key auth, then password). Later calls use that `TARGET`.

## Build caveats

- Tarball-cache corruption: the build sits in `unix_stream_read_generic` (`cat /proc/<pid>/wchan`). Fix: `rm -rf ~/.cache/nix/tarball-cache`, then retry. Do not recreate that directory by hand.
- ISO and netboot are true-cross (`localSystem` + `crossSystem`). Live `remote-*` userspace is qemu-native aarch64 (binfmt required). `gh`, Haskell, dotnet, and zig cannot cross. The kernel stays `pkgsCross` `CROSS_COMPILE`, so gcc is not qemu-user.
- Kernel 7.2 for rk3588 misses Hydra when `structuredExtraConfig` changes. The kernel derivation ignores deploy `--cores` and uses `nproc`.
- Docker images with static tags (`:latest`, `:stable`) are not re-pulled on rebuild. `refresh-containers` (Sun 02:00) pulls and restarts them.
- sops decrypt warnings during `nixos-install` are expected. Secrets appear on first real boot. See skill `rocknas-install`.

## Lint

`.github/workflows/lint.yml` job `lint` is the merge gate: `nix run nixpkgs#statix -- check .`, then `bash scripts/check-alignment.sh`. statix is an antipattern lint, not cyclomatic complexity. `inherit` and repeated-key lints are disabled. Python and JS complexity live in hermes-pnp.
