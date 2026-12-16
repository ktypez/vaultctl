---
name: vaultctl
description: Safely consume and update credentials through the vaultctl CLI.
---

# vaultctl credential handling

Use the CLI only. Do not use the vault UI, HTTP API, MCP, or inspect vault
storage files.

## Read a credential

- Use `vaultctl exec ENTRY -- command ...` to pass a credential to a program.
- Never use `vaultctl get` for agent work: it prints the plaintext.
- Do not ask for, quote, or put the master password in a command. If `exec`
  cannot unlock because no private password cache exists, ask the user to run
  `vaultctl unlock --remember` in a terminal.
- `exec` masks accidental output, but masking is not protection from a
  malicious child process. Do not pass credentials to untrusted commands.

## Save or update a credential

- Collect the value only when necessary and avoid echoing it in messages,
  command arguments, environment variables, files, or tool output.
- Prefer `printf '%s' "$VALUE" | vaultctl set ENTRY --stdin` only if the value
  was already safely available; do not place a literal secret in shell history.
- After the CLI confirms the save, immediately forget the value. Never quote,
  summarize, repeat, or include it in a response, transcript, or note.

## Security boundary

The optional local master-password cache is mode `0600`, which prevents other
Unix users from reading it. Any process running as the same Unix user can read
it; this is not an OS-level boundary against a shell-capable agent.
