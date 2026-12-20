# Agent Isolation & Security Best Practices (YOLO Mode vs. Host Execution)

This document summarizes enterprise security practices for running autonomous ("YOLO-mode") LLM coding agents alongside a local workstation setup (`local-infra` rootless Podman services + `krunvm` microVMs).

---

## 1. Why Enterprises Don't Use Host Multi-User Shared Folders for YOLO Agents

Creating a second non-sudoer host user (e.g., `agent1`) and sharing a workspace directory via Unix groups + POSIX ACLs (`setfacl`) blocks direct access to `/home/<dev_user>`, **but it is a legacy multi-user Linux pattern rather than modern enterprise practice**:

1. **Too broad a blast radius:** A shared host workspace user can read and modify **every** repository and `.env` file inside the shared workspace at once, rather than being scoped to a single task or repo.
2. **Localhost & network exposure:** Any host user can reach services bound to `127.0.0.1` (`chdb_brain`, RustFS, local databases, dev servers) and make unrestricted outbound connections to exfiltrate source code or secrets.
3. **Shared host kernel & resources:** There is no kernel/namespace isolation, CPU/RAM/PID cap enforcement, or clean ephemeral rollback if an agent corrupts system dependencies or fills disk.
4. **Ongoing tooling friction:** POSIX ACLs, `umask` defaults, editor/compiler atomic temp-file `rename()`, and `git` ownership checks (`dubious ownership`, `core.sharedRepository`) routinely conflict across multiple host UIDs.

---

## 2. Modern Enterprise Agentic Practice (5-Layer Model)

| Layer | Enterprise Standard | Purpose |
| :--- | :--- | :--- |
| **1. Execution boundary** | **Ephemeral MicroVMs** (Firecracker, Kata, `libkrun`/`krunvm`, Cloud Devboxes) or **rootless devcontainers** | Separate kernel/namespace, strict resource caps, and disposable state per task. |
| **2. Filesystem scope** | **Single repo / single `git worktree` only** | Agent cannot read or mutate unrelated repositories or `.env` files. |
| **3. Credentials ("secretless agent")** | **Zero SSH keys or master API keys inside the sandbox.** Credentials stay in a **host/network proxy** or use **short-lived, single-repo tokens** (PR-only, no push to `main`). | Even full compromise of the agent cannot extract raw long-lived keys. |
| **4. Network egress** | **Outbound proxy / allowlist** (LLM APIs + package registries only) | Mitigates prompt-injected data exfiltration. |
| **5. Privilege separation** | **Autonomous/YOLO inside the sandbox; human review & `git push`/deploy outside** | Keeps a human at the trust boundary before code or credentials leave the sandbox. |

---

## 3. Recommended Local Workstation Architecture

```text
┌──────────────────────────────────────────────────────────────────────┐
│ Admin User (sudoer, separate TTY: Ctrl+Alt+F3)                       │
│ - OS updates, system config, high-value/production secrets           │
│ - Never accessed via `su` from the daily dev terminal                │
└──────────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────────┐
│ Daily Dev User (non-sudoer host account)                             │
│ - Rootless Podman + SELinux (`:Z` bind mounts) for `local-infra`     │
│ - Interactive (approval-mode) agent sessions only — NO YOLO on host  │
│ - Encrypted SSH key (`ssh-keygen -p -a 100`) or FIDO2 (`ed25519-sk`) │
│ - VS Code Workspace Trust enabled                                    │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ Single repo / git worktree mount only
                                │ (no ~/.ssh, no SSH ForwardAgent)
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│ krunvm MicroVM (KVM isolation boundary)                              │
│ - Dedicated environment for autonomous / YOLO-mode agents            │
│ - Scoped, spend-capped API credentials only                          │
│ - Connects to shared host `chdb_brain` MCP over HTTP when needed     │
└──────────────────────────────────────────────────────────────────────┘
```

### Concrete Workstation Rules

- **Admin separation via clean TTY:** Perform privileged administration by switching to a separate virtual console (`Ctrl+Alt+F3`) and logging in directly as your sudoer admin account. Never `su` to an admin account from inside the daily dev user's shell or IDE terminal.
- **Keep YOLO mode off on the host user:** Because a daily-driver host account holds browser sessions, personal files, local API tokens, and `SSH_AUTH_SOCK`, run agents on the host only in interactive approval mode.
- **Treat IDE Flatpaks as packaging, not sandboxing:** Flatpak apps configured with `org.freedesktop.Flatpak=talk`, `filesystems=host`, and `sockets=ssh-auth` (such as `com.visualstudio.code`) can execute host commands as your user via `flatpak-spawn --host` and access your host SSH agent. Keep **VS Code Workspace Trust** enabled and avoid trusting parent directories (e.g., `~/workspace`).
- **Protect daily SSH keys:** Encrypt private keys on disk with a strong passphrase (`ssh-keygen -p -a 100 -f ~/.ssh/id_ed25519`) or use a hardware FIDO2 key (`ed25519-sk`). Clear cached agent keys (`ssh-add -D`) or unset `SSH_AUTH_SOCK` before running untrusted tasks.
- **Scope `krunvm` mounts and credentials:** Mount only the single target repository (or `git worktree`) into `krunvm`. Never mount `~/` or `~/.ssh`, and keep `ForwardAgent` disabled. Review diffs and run `git push` from the host after the VM task finishes.

---

## 4. Avoiding Concurrent Write Conflicts

Even when host and `krunvm` map to the same host UID, two agents modifying the same working tree simultaneously can overwrite edits or collide on `.git/index.lock` and build artifacts. Use a separate `git worktree` per VM task:

```bash
# On host: create an isolated working tree and branch for the VM agent
git worktree add ../<repo>-vm-agent -b agent/task-1

# After reviewing and merging on the host, remove the worktree
git worktree remove ../<repo>-vm-agent
```
