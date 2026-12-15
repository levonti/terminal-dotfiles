# Terminal dotfiles

**English** · [Русский](README.ru.md)

[Clean install](#install-on-a-clean-system) · [Update and rollback](#update-and-rollback) · [Ubuntu migration](#migrate-an-existing-ubuntu-2404-setup) · [Kitty network panel](#kitty-network-panel) · [Local overrides](#local-overrides)

[Task list](TODO.md) · [Assessment](docs/assessment.md) · [Verified versions](docs/versions.md) · [CI](docs/ci.md)

Shared configuration for Kitty, Zsh, Bash, Starship, and zoxide on macOS, Ubuntu 24.04 with GNOME or KDE Plasma, and Debian 13 with KDE Plasma. The setup gives you the same prompt, colors, font, and terminal shortcuts across machines.

## What's included

| Stow package | Path in your home directory | Purpose |
| --- | --- | --- |
| `zsh` | `~/.zshrc`, `~/.config/terminal-dotfiles/ssh.zsh` | Completion, zoxide, Starship and SSH compatibility |
| `zsh` | `~/.config/terminal-dotfiles/kube-environment`, `~/.config/terminal-dotfiles/kube_environment.py` | Kubernetes launcher and resolver shared by Zsh and Bash |
| `bash` | `~/.bashrc` | Starship, zoxide, and SSH compatibility in interactive Bash, with private settings in `~/.bashrc.local` |
| `kitty` | `~/.config/kitty/kitty.conf`, `~/.config/kitty/tab_bar.py` | Appearance, tabs, windows, and `Command`/`Super` shortcuts |
| `starship` | `~/.config/starship.toml` | Shared prompt |

zoxide provides `z` and `zi`. Install fzf for interactive selection with `zi`. Each machine keeps its own database of visited directories. You can use the setup without Oh My Zsh, Powerlevel10k, or autojump.

## Install on a clean system

Follow the guide for your platform to install Git, GNU Stow, Kitty, Starship, zoxide, fzf, the Zsh plugins, and the font. The linked platform guides and the rest of the project documentation are in Russian.

[macOS](docs/macos.md) · [Ubuntu GNOME](docs/ubuntu-24.04-gnome.md) · [Ubuntu KDE](docs/ubuntu-24.04-kde.md) · [Debian KDE](docs/debian-13-kde.md)

Run these commands on the same machine after installing the prerequisites.

```sh
mkdir -p "$HOME/work/github.com/levonti" &&
  git clone https://github.com/levonti/terminal-dotfiles.git "$HOME/work/github.com/levonti/terminal-dotfiles" &&
  cd "$HOME/work/github.com/levonti/terminal-dotfiles"
```

From the root of the clone, add the tools from the guide to the current shell's `PATH`, install the links and check them.

```sh
export PATH="$HOME/.local/bin:$PATH"
stow --no-folding --simulate --verbose --target="$HOME" zsh kitty starship &&
  stow --no-folding --target="$HOME" zsh kitty starship &&
  sh scripts/install-bash.sh &&
  sh scripts/doctor.sh
```

Stow creates seven symlinks on a clean system, including two Kubernetes helper files. The Bash installer adds the eighth. To migrate existing configuration files on Ubuntu 24.04, use the [migration instructions](#migrate-an-existing-ubuntu-2404-setup).

`--no-folding` keeps directories in `$HOME` as ordinary directories, so you can store private files alongside the managed symlinks. [GNU Stow manual](https://www.gnu.org/software/stow/manual/stow.html).

Start `zsh -l` and run `starship --version`, `zoxide --version`, `fzf --version`, `type z`, and `type zi`. Then start `bash` and check that the prompt shows the `bash` label and that `z` and `zi` are still available. Run `exit` to return to Zsh. Check the Kitty version as described in the platform guide. If Zsh is already installed and your default shell is different, follow the guide's shell change step and log in again.

### Check the installation

Run `sh scripts/doctor.sh` from the checkout that supplies your links. It checks local versions, all eight links and exported path overrides without writing files, sourcing your overrides or contacting a cluster. Run it with the same environment as your terminal.

- `ERROR` (exit 1) indicates a problem with Git, Perl, GNU Stow, Zsh, Bash, Kitty, Starship, a link or a configuration path. A readable `STARSHIP_CONFIG` is allowed.
- `WARN` alone (exit 0) indicates an optional feature is unavailable, such as zoxide, fzf, the Zsh plugins or Kubernetes tooling. The check looks for kubectl on `PATH` without running it.

For the optional Kubie runtime, `sh scripts/setup-kube-environment.sh --check` checks Python 3.10+ and PyYAML 6.0.3 offline. Omit `--check` to install or repair it with uv. Reruns reuse a healthy environment. The installer validates a replacement before switching and saves the old environment under `~/.local/share/terminal-dotfiles/.kube-env.*/previous`. It refuses to replace a symlink or a directory that is not a uv environment.

## Update and rollback

1. In the clone supplying the links, run `git status --short --branch`. Start on a clean `main`. Save the revision with `previous=$(git rev-parse HEAD)`, record the value of `"$previous"` and back up your [local overrides](docs/local-overrides.md) outside the clone. Keep the current shell open.
2. Run `git fetch origin main` and review `git diff --name-status HEAD origin/main`. Existing links pick up changes immediately when you run `git merge --ff-only origin/main`. Stop on conflicts or divergence.
3. Run `sh scripts/install.sh --check`. Review any proposed backups before running `sh scripts/install.sh --migrate` for missing links or a stale `.zshrc.zwc`. Run `sh scripts/install-bash.sh` separately for Bash. If you use Kubie, check its runtime as described above.
4. Reload Kitty with `Ctrl+Shift+F5` on either platform or `Ctrl+Command+,` on macOS. Once loaded, the Mac config also accepts `Ctrl+Command+=` on the same key in U.S. and Russian PC layouts, with or without Shift. Open a new tab and re-enter Kubie if needed. Existing shells can retain old hooks. Run `sh scripts/doctor.sh` from the clone and [check your overrides](docs/local-overrides.md#проверка-после-обновления).

**Rollback.** In the same shell and a clean clone, verify which links the update added before running `git switch --detach "$previous"`. Check the links against that revision's file list. Remove only verified links added by the update and restore any displaced originals from that run's backup to vacant paths. Git leaves private files and the Kubie runtime untouched. Recheck the installation and reload Kitty. Use `git switch main` to return to the updated version and repeat steps 3–4. [Restoring a migration (Russian)](docs/local-overrides.md#откат-миграции).

## Migrate an existing Ubuntu 24.04 setup

If Stow is missing, install it with `sudo apt install stow`. Preview the plan from the root of the clone.

```sh
sh scripts/install.sh --check
```

The preview lists files to back up, links to create, and configs already linked. The installer stops when a target path holds a symlink to another location, a broken symlink, or a directory where a file is expected. It also stops when a parent directory is a symlink. For each path it will change, it checks write and search permissions on the nearest existing parent directory.

The installer targets `~/.zshrc` and `~/.config/kitty`. If `ZDOTDIR` or `KITTY_CONFIG_DIRECTORY` points elsewhere, or Kitty finds a different `kitty.conf` through `XDG_CONFIG_HOME`, the installer prints both paths and stops. Run it with the same environment as Zsh and Kitty. If you set `ZDOTDIR` only inside Zsh, export it before running the check. If you start Kitty with `--config`, compare that path with `~/.config/kitty/kitty.conf`. You can use `STARSHIP_CONFIG` as a local Starship override.

Apply the migration once the check passes.

```sh
sh scripts/install.sh --migrate
```

The installer reruns the checks and moves conflicting Zsh, Kitty, and Starship files into a new private `~/.terminal-dotfiles-backup.*` directory, preserving their relative paths. It also backs up a regular `~/.zshrc.zwc` file so Zsh loads the shared `.zshrc`. It then runs Stow in simulation mode, applies the plan, and verifies all seven symlinks.

If a step fails, the installer removes the links created in that run and restores the originals, including `.zshrc.zwc`. If it cannot restore a file, it leaves the file in the backup and prints the backup path. Rerunning a successful migration preserves existing links and backups.

Compare the saved configs with the shared ones and merge the settings you want to keep into your local override files. To install Bash, run `sh scripts/install-bash.sh` separately. [Local overrides](#local-overrides).

## Bash on macOS and Linux

`scripts/install-bash.sh` installs the same Bash package on macOS, Ubuntu, and Debian. If a regular `~/.bashrc` exists, the installer moves it to `~/.bashrc.local` and creates a link to the shared config. The shared config sources the local file before initializing zoxide and Starship. If both a regular `~/.bashrc` and `~/.bashrc.local` exist, the installer stops. You can safely rerun it once the shared link is in place.

The first Stow pass runs in simulation mode, so its simulation warning is expected. The installer reports success after verifying the `~/.bashrc` link. If `.stowrc` enables simulation and the link is missing, the installer restores the original `.bashrc` and exits with an error.

Review `~/.bashrc.local` after migration and remove any duplicate Starship or zoxide initialization. Interactive non-login Bash reads `~/.bashrc`. If you start Bash with `--login`, arrange for your existing `~/.bash_profile` to source `~/.bashrc` when needed. [Bash startup files](https://www.gnu.org/software/bash/manual/html_node/Bash-Startup-Files.html).

Bash uses the shared left prompt, including the shell label. Displaying Starship's `right_format` in Bash requires Ble.sh 0.4 or later. [Starship documentation](https://starship.rs/advanced-config/#enable-right-prompt).

## Local overrides

The shared `.zshrc` adds the standard user and Homebrew binary directories to `PATH`. It then sources `~/.zshrc.local` before initializing tools and `~/.zshrc.local.post` after the main settings. The shared `.bashrc` sources `~/.bashrc.local` before initializing zoxide and Starship. Kitty loads the optional `~/.config/kitty/kitty.local.conf` at the end of its config. Set `STARSHIP_CONFIG` to use a complete local Starship config. [Local overrides guide (Russian)](docs/local-overrides.md).

## Kubernetes in Zsh and Bash

Optional Kubie keeps Kubernetes contexts and namespaces separate across tabs. The sample configuration reads individual kubeconfigs from `~/.kube/configs/`. Select a context with `kubie ctx` and a namespace with `kubie ns`. The menu preserves the original context names.

Within a Kubie session, Starship and Kitty show a colored environment badge, a separate cluster category (LAB, LOCAL, CORP or PUBLIC), and `context / namespace`. The resolver gets the category from the original kubeconfig directory and supports exact overrides for the environment. An optional display label can shorten the exact context name. Install the optional runtime with `sh scripts/setup-kube-environment.sh`. [Setup and diagnostics (Russian)](docs/kubie.md).

Zsh and Bash resolve the labels once per prompt, even when both Starship and Kitty are active. Changes to the context, namespace or environment settings appear at the next prompt. Outside Kubie the shell skips the helper.

With a custom `STARSHIP_CONFIG`, copy `[env_var.kube_environment]` from the [shared TOML](starship/.config/starship.toml) and include `${env_var.kube_environment}` in the top-level `format`. Replace the old `[custom.kube_environment]` module and its reference. The shell exports `TERMINAL_DOTFILES_KUBE_PROMPT`. [Example (Russian)](docs/kubie.md#локальный-конфиг-starship).

If the active kubeconfig is unreadable or the environment cannot be verified, both show `?ENV`. Run `~/.config/terminal-dotfiles/kube-environment --json` in that session to check `reason`. The badges disappear when you leave Kubie or point `KUBECONFIG` at a different file.

## Kitty tabs

Click `+` after the last tab or double-click empty space on the tab bar to open a tab. The bar appears with one tab. The `custom` style enlarges the button.

In the horizontal [network panel](#kitty-network-panel) (`custom`), click `×` to close the tab under the pointer. When space is tight only the active tab may show `×`. It disappears on very narrow tabs and on the last remaining tab. Kitty still handles confirmation. In any style, use `Command/Super+W` to close the active tab.

The tab bar uses a flat layout with gaps, a high-contrast active tab, numbers, and compact titles. Use `Command/Super+1…9` to jump to a tab by number, `Command/Super+P` to open the tab list, and `Command/Super+Shift+T` to name the session. On Ubuntu, use `Ctrl+Shift+1…9` to jump to a tab and `Ctrl+Shift+Left/Right` to move between adjacent tabs. The numbered shortcuts override Kitty's pane shortcuts on Ubuntu. [Ubuntu GNOME (Russian)](docs/ubuntu-24.04-gnome.md) · [Ubuntu KDE (Russian)](docs/ubuntu-24.04-kde.md).

Tab titles retain the directory while a program runs (for example, `project htop`) and include the host and command reported by the server over SSH. Kubie tabs give the environment badge and cluster category priority when space runs short. Starship separates context from the input line and shows Git status counters. [Appearance and prompt options (Russian)](docs/appearance.md) · [Kitty tab settings (Russian)](docs/kitty-tabs.md).

Local Bash and Zsh keep command lines out of Kitty metadata. Tabs show the foreground executable name when the OS can identify it. Builtins and very short commands may show only the directory or Kubie labels. After updating, reload Kitty and open a new tab to pick up the new shell integration settings. Shell history and scrollback still contain typed input.

### Kitty network panel

On Ubuntu 24.04, the panel shows local inbound and outbound traffic even with one tab. Install the latest stable Kitty from the official installer. The Ubuntu 24.04 `apt` package (Kitty 0.32.2) lacks the API the panel uses. If you already linked `kitty.conf` and `tab_bar.py` with Stow, updating the clone is enough to update those files. [Linux installation and desktop launcher (Russian)](docs/linux-install.md#3-zoxide-fzf-starship-и-kitty).

```sh
installer_file=$(mktemp) &&
  curl -fsSL https://sw.kovidgoyal.net/kitty/installer.sh -o "$installer_file" &&
  sh "$installer_file" launch=n &&
  rm -f "$installer_file" &&
  "$HOME/.local/kitty.app/bin/kitty" --version
```

Use `"$HOME/.local/kitty.app/bin/kitty"` to start the new version. In a wide Kitty window, look for `Linux`, `↓` and `↑` at the top right.

To enable the panel on this device, including with one tab, run the following command.

```sh
printf '%s\n' 'tab_bar_style custom' 'tab_bar_min_tabs 1' > "$HOME/.config/kitty/terminal-dotfiles-network.conf"
```

To disable it and show the regular tab bar even with one tab, run the following command.

```sh
printf '%s\n' 'tab_bar_style fade' 'tab_bar_min_tabs 1' > "$HOME/.config/kitty/terminal-dotfiles-network.conf"
```

Reload Kitty with `Ctrl+Shift+F5` on Linux or `Ctrl+Command+,` on macOS. These commands change only the dedicated override, which Kitty reads after `kitty.local.conf`. Remove it with `rm -f "$HOME/.config/kitty/terminal-dotfiles-network.conf"` to return to the other configuration files. [Network panel guide (Russian)](docs/network-panel.md).

## SSH from Kitty

In interactive Zsh and Bash, the regular `ssh` command uses `TERM=xterm-256color` for every host. On nested SSH connections, each hop inherits that terminal type unless an intermediate host overrides it. Kitty keeps its own local `TERM`. [SSH setup and verification guide (Russian)](docs/ssh.md).

Keep private configs, shell history, the zoxide database, keys, and tokens outside the public repository. The `examples/` directory contains safe sample files.

## Compatibility and testing

The [version list](docs/versions.md) separates the 2026-12-12 checks on macOS 27.2 arm64 from CI and the versions in the install guides. CI does not exercise a Kitty window, desktop shortcuts or a live SSH server. GNOME and KDE may intercept global `Super` shortcuts. See the [Kitty shortcuts](docs/keybindings.md) and platform guides.

The [CI guide (Russian)](docs/ci.md) explains how to run the full suite locally. CI covers Ubuntu 24.04, macOS 15 with both system and Homebrew Bash, and Debian 13 in a container. Skipped tests fail CI.
