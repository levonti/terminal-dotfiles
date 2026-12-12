# Working on terminal-dotfiles

Start with [README](README.md), the [task list](TODO.md) and the
[assessment](docs/assessment.md). Keep changes scoped to the selected task.
Keep this file in English and update both READMEs together when behavior changes.
Write project guides in Russian.

## Workspace and delivery

- The main checkout may supply live shell and Kitty files through GNU Stow.
  Develop on a separate branch and linked worktree based on the verified main
  revision. Check the root, common Git directory, remote, HEAD, worktrees and
  local changes first. Preserve user files and staging state.
- Use a disposable HOME for tests and migrations. Never capture personal
  histories, shell overrides, kubeconfigs or credentials in fixtures, logs or PRs.
  Keep local overrides outside the repository.
- Keep one task per PR. Update the relevant task and include reproducible
  checks. Keep proposed targets separate from observed results. Record
  skipped checks, including any missing desktop or OS coverage.
- Publishing and merging require user authorization. Before merging, get an
  independent review without unresolved blockers and green CI covering the
  reviewed head and current base. Check merge parents and tree for synthetic
  merge runs. Recheck after changes. Verify the resulting main revision.

## Checks

Use a virtual environment created with `uv venv`. Run from the repository root
with a fresh temporary directory and installed tools from [CI](.github/workflows/ci.yml).

```sh
test_dir=$(mktemp -d) &&
  uv venv --python '>=3.10' "$test_dir/venv" &&
  uv pip install --python "$test_dir/venv/bin/python" PyYAML==6.0.3 &&
  "$test_dir/venv/bin/python" -B -m unittest discover -s tests -v
```

Run `shellcheck scripts/*.sh`, `zsh -n zsh/.zshrc`, `bash -n bash/.bashrc`
and `git diff --check`. Inspect skips. Use real interactive key presses in a
PTY for completion changes. Check both tab styles for layout changes.

## Runtime constraints

- Preserve optional tools, local hooks, SSH compatibility and startup with
  missing dependencies. See [overrides](docs/local-overrides.md).
- Keep prompt rendering offline. Use synthetic kubeconfigs and disable
  namespace validation in integration tests. Guard against API calls.
- Keep [Kubie](docs/kubie.md) environment and category distinct. Resolve
  them from verified sources. Never infer production status from a name.
- Publish only necessary tab metadata. Exclude arguments and assignment
  values. Keep remote SSH sessions outside the local state protocol.
