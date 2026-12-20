# Config

Personal dotfiles for macOS and Debian.

## Install

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/MarlinL/config/master/setup.sh)"
```

The repository is cloned to `~/.config` through SSH when that directory is missing or empty. GitHub SSH access is required. A non-empty `~/.config` is reused only when its `origin` matches this repository; otherwise setup refuses to touch it.

## Existing checkout

```bash
./setup.sh
```

## Dry run

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/MarlinL/config/master/setup.sh)" --dry-run
```

## Zsh render test

```bash
./setup.sh --test /tmp/zshrc-preview
```

## Layout

- `zsh/`: shared and platform-specific Zsh configuration, plus the internal rendering engine.
- `zsh-plugin/`: custom Zsh plugins.
- `ghostty/`: Ghostty configuration.

## Machine environment

Keep machine-specific environment variables in `~/.config/.env`. This file is
explicitly ignored by Git. It is a configuration file, not a Shell script:

```dotenv
NO_PROXY="127.0.0.1"
```

`zsh/before.zshrc` parses single-line `KEY=value` assignments into environment
variables before loading plugins and the remaining shared Zsh blocks. Later
assignments override these machine defaults. Whitespace around `=`, empty
values, single/double quotes, blank lines, and comments outside quotes are
supported. Double-quoted `\n` and `\r` represent line breaks. Variables and
command substitutions remain literal text; the file is never executed and
does not use `export` statements. Missing files and invalid assignment lines
are skipped. Edit this file directly for machine-specific values; `myconfig` does
not embed it in the generated `~/.zshrc` or synchronize it into the repository.

## agy wrapper

`zsh-plugin/agy.zsh` is loaded automatically by the shared Zsh startup block.
For an already open shell, load it once:

```zsh
source ~/.config/zsh-plugin/agy.zsh
agy --help
```

Before invoking the real `agy` executable, the `agy` wrapper parses a readable
`~/.gemini/.env` file using the same data-only `KEY=value` rules as
`~/.config/.env` (literal values, no Shell execution or variable expansion,
missing files and invalid lines skipped). Loaded variables are exported only to
the `agy` child process and do not leak into the calling shell. All arguments,
working directory, and exit status are forwarded unchanged.

Run the isolated wrapper checks with `python3 zsh-plugin/tests/test_agy.py`.

## Orb agy

`zsh-plugin/myagy.zsh` is loaded automatically by the shared Zsh startup block.
For an already open shell, load it once:

```zsh
source ~/.config/zsh-plugin/myagy.zsh
cd ~/Project/my-project
myagy
myagy --continue
myagy --conversation=7766ba2b-e739-4845-a43b-cfa124cfe6d1
```

`myagy` connects with `ssh -t agy`, enters `/mnt/mac` followed by the current
host directory's resolved absolute path, and runs `agy` only if that directory
change succeeds. It requires the SSH alias `agy`, Orb's `/mnt/mac` host mount,
and an `agy` command available in the remote shell. Paths containing spaces or
quotes are preserved. `myagy --help` or `myagy -h` alone prints local usage;
all other arguments are forwarded unchanged to remote `agy`, including empty
arguments, `--name=value`, and separate option values. Quote arguments in your
local shell as usual, for example `myagy -i "Explain this project"`.
Exiting the remote command returns to the unchanged local directory.

## Codex accounts

`zsh-plugin/mycodex.zsh` is loaded by the shared Zsh startup block. Each account
owns one ordinary credential file at `~/.config/codex/<account>/auth.json`.
The original `CODEX_HOME/auth.json` (`~/.codex/auth.json` by default) is only a
symlink selecting the default account.

```zsh
mycodex info                # Show the default auth file path and account CLI home paths
mycodex new aab             # Create an account home and run native Codex login
mycodex codex -auth aab     # Run this account without changing the default
mycodex codex login -auth aab # Log in again, including after logout or failed login
mycodex set aab             # Select this account for the original Codex home
mycodex claim               # Reassign non-NULL history in state_5.sqlite to the current default account
mycodex delete aab          # Delete its credentials; keep its directory and records
mycodex --help
```

`info` shows the full path of the default authorization file after resolving
the original Codex home's `auth.json` link, followed by each account's CLI
`CODEX_HOME`. It omits the authorization root, the redundant original home path,
and a separate default account name. Missing or abnormal auth files are marked.
Credentials are not opened and their login validity is not checked. The command
does not list runtime contents or write files.

`new` creates the account home and invokes native `codex login` there with file
credential storage. It does not switch the default account or restart servers.
A failed login returns the native exit status and leaves the directory for a
retry with `new` (if no credential file exists) or `codex login -auth <account>`.
An existing credential file is never overwritten by `new`.

`set` requires an existing ordinary account credential file and switches only
the default authorization entry directly to that file. An unmanaged default
file or link is refused without overwriting it or creating another credential
copy; arrange it inside an account directory first. Switching the default
account or deleting its credentials stops matching `codex app-server` processes
owned by the current user; a Codex client starts a new one when needed. Restart
a separately launched app-server yourself. Set
`cli_auth_credentials_store = "file"` in the original `CODEX_HOME/config.toml`;
see the [Codex authentication documentation](https://learn.chatgpt.com/docs/auth).

`claim` reads only the ChatGPT user/account identifiers from the current default
`CODEX_HOME/auth.json` (without logging tokens or passing secrets in `argv`),
stops matching `codex app-server` processes, writes an atomic `0600` backup
(`state_5.sqlite-backup.<timestamp>.<pid>`), and updates non-NULL
`creator_user_id` / `creator_account_id` rows in `state_5.sqlite` (under
`CODEX_SQLITE_HOME` or `CODEX_HOME`) to match the current default account while
preserving legacy `NULL` threads and rollout `.jsonl` files unchanged. It
requires `sqlite3` and `base64`, and is a no-op when no rows need updating.

Only `~/.config/codex/<account>/auth.json` stores account credentials. The
original `CODEX_HOME/auth.json` is the single default-account selector and links
directly to the chosen account's file. There are no flat `<account>.auth.json`
files, compatibility auth links, automatic legacy imports, or credential copies
outside account homes. Existing installations must complete their one-time
layout migration before using these commands. Account homes must contain an
ordinary `auth.json`, not an auth symlink. Credential locking (`auth.lock`)
stays account-local.

To use multiple accounts concurrently, run `mycodex codex -auth marlinl` in one
terminal and `mycodex codex -auth aab` in another. The wrapper consumes exactly
one `-auth <account>` before `--`, anywhere among the Codex arguments, and
forwards the remaining arguments unchanged. Native profiles use `-p` or
`--profile`; arguments after `--` are passed verbatim. For example:

```zsh
mycodex codex resume <id> -auth marlinl
mycodex codex exec -auth marlinl "Explain this repository"
mycodex codex -auth marlinl --profile work
mycodex codex -auth marlinl -- "A prompt containing -auth literally"
```

The native CLI runs with `--no-daemon` and file credentials, using the real
`~/.config/codex/<account>/` directory as its `CODEX_HOME`. Login, logout, and
credential refresh operate directly on that account's ordinary `auth.json`.
`agents` and `--remote` are incompatible with `--no-daemon`; explicitly invoking
`app-server` still starts the requested native server.

Configuration, `.env`, instructions, profiles, plugins, skills, sessions,
archived sessions, history, and other shared data link to the original Codex
home (`CODEX_HOME` before invocation, or `~/.codex`). Shared directories are
created if missing. The plugin never sources `.env`. Cwd and ordinary environment
values are inherited; `OPENAI_API_KEY`, `CODEX_API_KEY`, and `CODEX_ACCESS_TOKEN`
are cleared for the child. Launching an account never switches the default auth.
SQLite uses inherited `CODEX_SQLITE_HOME`, or the original home as fallback;
native `sqlite_home` takes precedence. Individual database/sidecar files are
never linked. Daemon, IPC, temporary, and process-manager state stay account-local.
Conflicting shared entries stop the operation without being overwritten.

Exit sessions using an account before deleting its credentials. Deletion removes
the default link only if it resolves to that account. The account directory and
records are retained. A native client that replaces the original home's default
auth symlink can detach that client from the selected account; `set` refuses
that unmanaged file until it is arranged inside an account home. Concurrent native credential refresh remains native Codex
behavior.

Run the isolated account lifecycle checks with
`python3 zsh-plugin/tests/test_mycodex.py`. They use temporary homes and a fake
Codex executable; they do not sign in or stop real processes.

## Workflow

`setup.sh` installs platform packages, links `~/.zprofile` and `~/.vimrc`, generates
`~/.zshrc`, and changes the login shell to zsh when needed. On a later normal run
it checks packages, links, generated Zsh configuration, Git identity, and login
shell first; when all checks pass, it skips installation. It does not install
or start background services.

`zsh-plugin/myconfig.zsh` is loaded by the existing plugin loader. In an already
open shell, load it once with `source ~/.config/zsh-plugin/myconfig.zsh`.

```zsh
myconfig render                          # Generate ~/.zshrc and reload the current shell
myconfig render --print                  # Print the rendered configuration without applying it
myconfig render --output /tmp/zshrc-preview  # Write a preview file without reloading
myconfig check                           # Validate and report differences without writing
myconfig sync                            # Validate, write back, commit, and push
myconfig sync -m "Update Zsh prompt"       # Supply a commit message
```

`render` combines `before.zshrc`, the current platform's `zshrc.macos` or
`zshrc.debian`, and `after.zshrc`. It asks before replacing an existing output
and preserves that file or symlink in a timestamped backup. After a successful
default render, it sources `~/.zshrc` in the calling shell so the new configuration
takes effect immediately. Cancellation or failure does not reload the shell and
returns a nonzero status.

`render --print` writes only the validated configuration to stdout, without
writing files in the configuration repository or reloading the shell; redirect
it with `myconfig render --print > /tmp/zshrc` if needed. It refuses a pending
write-back transaction rather than recovering it. `--output FILE` retains explicit
file rendering with confirmation and backup, but does not reload the shell.

`check` validates Zsh syntax, exactly three fixed blocks in order, and absence
of content outside their boundaries. It reports differing source paths without
printing their contents. Differences are valid and return success; invalid
configuration returns a nonzero status. It does not change source files, the
Git index, persistent status, or logs. A pending write-back transaction is
reported instead of being recovered by a read-only check.

`sync` uses the same validation on a snapshot before writing blocks back through
a recoverable transaction. It commits changes only to the current platform's
three source blocks, preserving other staged and unstaged files. Existing staged
changes in those blocks must be resolved first. The current branch must have an
upstream; unpushed commits touching other files are refused. It pushes to that
upstream without pulling, rebasing, or forcing. A failed commit leaves the
write-back available to retry; a failed push retains the local commit, and a
later `sync` retries the push even when no new content changed.

There is no watcher or daemon. Editing `.zshrc` requires `myconfig sync` to save
and publish it; editing source blocks requires `myconfig render` to regenerate
it. Plugin files and `.env` are not part of the three-block commit scope.

If an older installation enabled weave, disable its existing service once
before using these commands. On macOS, run
`launchctl bootout gui/$(id -u)/com.marlinl.zshrc-weave` and move
`~/Library/LaunchAgents/com.marlinl.zshrc-weave.plist` to a backup filename. On
Debian, run `systemctl --user disable --now zshrc-weave.service` and move
`~/.config/systemd/user/zshrc-weave.service` to a backup filename, then run
`systemctl --user daemon-reload`. Normal setup no longer manages these legacy
service files.
