# purger

purger finds the caches that developer tools leave on your disk, shows how much space each cache uses, and removes the caches that you approve. It uses the cleanup command of each tool when the tool has one. It deletes a cache directory by hand only when no command exists, and only in these places:

- your home directory
- the temp folder that Claude Code keeps for your user (`/tmp/claude-` and your user ID)
- the temp and cache folders that macOS keeps for your user (`getconf DARWIN_USER_TEMP_DIR` and `getconf DARWIN_USER_CACHE_DIR`)

Without `--dangerous` and your explicit confirmation, purger never deletes your files or your projects. Some `caution` actions remove leftovers that you cannot recover, such as old logs, temp files, and stopped containers. purger lists them under `Cannot be recovered`, and it never selects them for you.

## What purger cleans

purger runs on macOS and Linux. Each supported tool is a plugin, and each plugin has one or more cleanup actions.

- `app-caches` (macOS): the caches of Slack, Discord, Cursor, VS Code, and Obsidian. Settings and sign-ins stay. purger skips each app that is open.
- `apt` (Linux): downloaded package files. Both actions run with sudo.
- `brew` (macOS, Linux): old formula versions, the download cache, and dependencies that nothing needs anymore.
- `browsers` (macOS): the page caches of Chrome, Dia, Brave, and Vivaldi. Sign-ins, history, and profiles stay. purger skips each browser that is open.
- `bun` (macOS, Linux): packages unused for 30 days, or the entire cache with `--dangerous`.
- `claude-code` (macOS, Linux): temp folders of Claude Code sessions with no activity in the last 2 days. Folders of open sessions stay. See [Clean Claude Code temp folders](#clean-claude-code-temp-folders).
- `cocoapods` (macOS): the pod download cache.
- `conda` (macOS, Linux): downloaded package tarballs, packages that no environment uses, the index cache, and logs.
- `corepack` (macOS, Linux): downloaded yarn, pnpm, and npm versions.
- `dnf` (Linux): downloaded package files. Runs with sudo.
- `docker` (macOS, Linux): the build cache, unused images, stopped containers, unused networks, and unused volumes.
- `flatpak` (Linux): runtimes and extensions that no app uses, in your user installation and, with sudo, the system installation.
- `go` (macOS, Linux): the build cache and the module download cache.
- `macports` (macOS): build files, source archives, and inactive ports. Both actions run with sudo.
- `maestro` (macOS, Linux): logs, screenshots, and local recordings of past `maestro test` runs, and the test results and crash reports that runs on iOS leave in temp folders. Skipped while Maestro runs.
- `mise` (macOS, Linux): stale cache files and unused tool versions, or the entire cache with `--dangerous`.
- `npm` (macOS, Linux): unneeded cache data and the npx cache, or the entire cache with `--dangerous`.
- `pacman` (Linux): cached package versions beyond the newest 3, and every cached version of uninstalled packages. Needs `paccache` from pacman-contrib, and runs with sudo.
- `pip` (macOS, Linux): the download and wheel cache, even when pip is no longer installed.
- `playwright` (macOS, Linux): browser builds older than the newest of each browser.
- `poetry` (macOS, Linux): the package cache and the virtualenvs Poetry created, even when Poetry is no longer installed. Follows `POETRY_CACHE_DIR` and `POETRY_VIRTUALENVS_PATH`.
- `pnpm` (macOS, Linux): store packages that no project uses, and registry metadata in formats the installed pnpm can no longer read.
- `podman` (macOS, Linux): unused images, stopped containers, pods, networks, and build cache, and unused volumes with `--dangerous`.
- `pre-commit` (macOS, Linux): unused hook repos, or the entire cache with `--dangerous`.
- `prek` (macOS, Linux): unused hook environments, or the entire cache with `--dangerous`.
- `projects` (macOS, Linux): tool caches, installed dependencies, and build output inside the project folders you list in the config. It does nothing until you set `paths`. See [Configuration](#configuration).
- `rip2` (macOS, Linux): the rip2 graveyard of deleted files. Runs only when `rip` on PATH is rip2.
- `ruby` (macOS, Linux): old gem versions that no installed gem needs.
- `simulators` (macOS): simulator devices the installed Xcode cannot run. With `--dangerous`, also the apps and data in the devices that are shut down. See [Reset simulators](#reset-simulators).
- `swiftpm` (macOS, Linux): cached package clones, manifests, and binary frameworks.
- `thumbnails` (Linux): the desktop file thumbnail cache.
- `trash` (macOS, Linux): everything in the Trash in your home folder. On macOS, the terminal needs Full Disk Access.
- `uv` (macOS, Linux): unused cache entries, or the entire cache with `--dangerous`.
- `xcode` (macOS): build products, compiled system modules, device debug symbols, and app archives. The compiled modules are skipped while Xcode, a build, or a debugger runs.
- `yarn` (macOS, Linux): the global package cache of Yarn 1, even when yarn is no longer installed. purger does not clean the cache of later Yarn versions, because projects load packages from it.

purger skips a plugin when its tool is not installed, is not running, is running a command that could use the files a cleanup removes, or does not apply to your platform. Some cleanups cannot run while an app is open. purger then skips only that cleanup. The clean screen lists it under `Skipped, the app is running`. If the screen does not open, purger prints a warning. To run it, close the app and run purger again. Pass `-v` to list the skipped plugins and the reason for each. Run `purger clean --dry-run` to see the actions that would run, with their risk tiers.

## Install

purger needs Python 3.13 or later.

To install purger with uv, run this command:

```bash
uv tool install purger
```

To install purger with pip, run this command:

```bash
pip install purger
```

Run purger as your normal user. purger refuses to run as root. It asks for sudo only for the actions that need it, such as the `apt` and `macports` actions.

## Quick start

Start with `purger info`. It measures each cache and prints a table with one row for each tool: the size of its cache and a short description. A check in the `Partial purge` column means that a clean removes only part of that size. Sizes of 5 GB or more are red, and sizes from 1 GB to 5 GB are yellow. `purger info` deletes nothing.

```bash
purger info
```

Then run `purger clean`. It opens a screen that lists each cleanup, its size, and what it costs. Select the cleanups that you want, and press `a` to start. At the end, it prints a table with the size of each cache before and after the clean, and the space that was freed.

```bash
purger clean
```

## The clean screen

`purger clean` lists every cleanup on one screen. The list has these groups:

| Group                         | What it holds                                                         | Selected at the start |
| ----------------------------- | --------------------------------------------------------------------- | --------------------- |
| `Safe, rebuilt automatically` | One row for each tool, which stands for all of its `safe` actions.    | Yes                   |
| `Downloads or rebuilds later` | `caution` actions that cost time or a download.                       | No                    |
| `Cannot be recovered`         | `caution` actions that remove data for good, such as old logs.        | No                    |
| `Dangerous`                   | `dangerous` actions. This group shows only with `--dangerous`.        | No                    |

If a tool or app is running, purger does not clean its files. The last group, `Skipped, the app is running`, lists these tools. The group shows the size of each app, but not the size of a command-line tool, because purger does not measure a tool while it runs. You cannot select these rows. To clean one, quit the app and run purger again.

If the list does not fit, its top and bottom borders show how many rows are out of view.

The details panel explains the highlighted row and shows the largest items in it. If purger does not know the size of a cleanup, the list shows `?`. If it knows only a part of the size, the list shows a `+` after that part. When purger knows the size of the whole cache of the tool, the panel gives it as the most space that the cleanup can free. The last line shows how many rows are selected and how much space they free. A `+` after the size means that at least one size is unknown.

Use these keys on the screen:

| Key                                     | Effect                                                                                                                            |
| --------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Up, Down, Page Up, Page Down, Home, End | Move the highlight.                                                                                                               |
| Space                                   | Select the row, or take the selection back.                                                                                       |
| `a`                                     | Clean the selected rows.                                                                                                          |
| `/`                                     | Type text to show only the rows that contain it. Press Enter to keep the filter and use the other keys again. Esc shows all rows. |
| `q`                                     | Close the screen and clean nothing.                                                                                               |
| Ctrl-C                                  | Stop purger and clean nothing.                                                                                                    |

If you select a `dangerous` action, purger names it and asks one more question before it starts. If you answer no, purger cleans only the other rows that you selected.

purger asks questions in the terminal instead of opening the screen in these cases:

- Only one row is available, as in `purger clean pip`.
- The terminal has less than 60 columns or 16 rows, or it cannot redraw its screen (`TERM=dumb`).
- The output goes to a file or to another program.

It then asks one question for all `safe` actions, and one for each other action.

## Commands

Both commands accept plugin names as arguments. Without names, a command uses every plugin.

```bash
purger info uv brew              # measure only the uv and Homebrew caches
purger info projects -v          # list each project and the space it uses
purger clean xcode --dry-run     # show what would be cleaned, change nothing
purger clean docker --dangerous  # also offer to remove unused Docker volumes
```

These options apply to both commands:

| Option        | Effect                                                                                                                                |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `--dangerous` | Include `dangerous` actions. Without it, purger hides them.                                                                           |
| `--json`      | Print exactly one JSON document on stdout instead of tables and messages.                                                             |
| `-v`, `-vv`   | Show what each size holds, such as each project or simulator, and the output of the tool commands. `-vv` also lists each row's paths. |

These options apply to `purger clean` only:

| Option            | Effect                                                                                                                        |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `--dry-run`, `-n` | Show one line per action, with the size it would delete or the command it would run. purger asks nothing and changes nothing. |
| `--yes`, `-y`     | Approve all `safe` actions. The clean screen then lists only the other actions, and `q` also cancels the `safe` ones.         |

## Configuration

purger works without a config file. Create one to turn off plugins or to change plugin settings.

purger looks for the file in this order:

1. The path in the `PURGER_CONFIG` environment variable. The file must exist.
2. `$XDG_CONFIG_HOME/purger/config.toml`.
3. `~/.config/purger/config.toml`.

If no file exists, purger uses its defaults.

```toml
# Plugins that `purger info` and `purger clean` leave out when you name no plugin.
skip = ["docker", "xcode"]

# Settings for one plugin. This table is an example: `example` and `roots` are
# placeholders, not a real plugin or setting.
[plugins.example]
roots = ["~/code", "~/work"]
```

The `skip` setting applies only when you name no plugins. If you name a plugin on the command line, purger measures it even when `skip` lists it. A skipped plugin appears in the `skipped` list with the reason `disabled`.

An environment variable replaces the same setting in the file. Set `PURGER_SKIP` for the general `skip` setting. For a plugin setting, join the plugin name and the setting name with two underscores, in upper case. A hyphen in the plugin name becomes an underscore. Write a list as comma-separated values.

```bash
PURGER_SKIP=docker,xcode purger info
PURGER_EXAMPLE__ROOTS=~/code,~/work purger info example
```

purger prints a warning on stderr for an unknown key or plugin name. It exits with code `2` for an invalid value or a file that is not valid TOML. With `--json`, the error document has the code `config_error`.

The config never changes what needs confirmation. You cannot set `--yes`, `--dangerous`, or a tier in the file.

### Clean project folders

The `projects` plugin looks for leftovers inside your project folders, such as `.mypy_cache`, `node_modules`, and `.venv`. It scans only the folders in `paths`. Each one must be an absolute path (or start with `~/`) to an existing folder inside your home folder, on the same device as your home folder. purger ignores these paths and prints a warning: a relative path, a path outside your home folder, your home folder itself, a folder that does not exist, and a path on another device.

```toml
[plugins.projects]
# Folders that hold your projects. Env var: PURGER_PROJECTS__PATHS
paths = ["~/repos"]
# Folder levels to search below each path. Env var: PURGER_PROJECTS__MAX_DEPTH
max_depth = 6
# Leave a project alone when a file in it changed within this many days.
# 0 turns the check off. Env var: PURGER_PROJECTS__RECENT_DAYS
recent_days = 7
# Folder names, patterns, or absolute paths that purger never removes or
# searches for leftovers. A recent change inside one still keeps its project.
# A path must start with / or ~/.
# Env var: PURGER_PROJECTS__EXCLUDE
exclude = ["~/repos/keep", "vendor"]
# Extra folder names or patterns to offer for removal. No slashes.
# Env var: PURGER_PROJECTS__INCLUDE
include = ["scratch"]
```

purger always leaves alone folders that hold git-tracked files. It also leaves alone a project with recent file changes, for every action, including the `safe` caches. It removes `build`, `dist`, and `target` only when git tracks the project file next to them, such as `package.json` or `Cargo.toml`. The `caches` action is `safe`. The `dependencies`, `builds`, and `custom` actions are `caution`.

### Clean Claude Code temp folders

Claude Code gives each session a temp folder for scratch files and task output, and leaves the folder behind when the session ends. The `claude-code` plugin offers to remove the folders of past sessions. You cannot recover them. Your transcripts and settings stay.

purger keeps the folder of every open session, and each folder that the transcript of an open session names. It leaves empty folders alone. If it cannot tell which sessions are open, it offers nothing and prints a warning.

```toml
[plugins.claude-code]
# Leave a folder alone when a file in it changed within this many days. The minimum is 1.
# Env var: PURGER_CLAUDE_CODE__IDLE_DAYS
idle_days = 2
```

The plugin covers only the default temp location, `/tmp/claude-` and your user ID. It does not follow `CLAUDE_CODE_TMPDIR`.

> **CAUTION:** Close the Claude Code sessions that use a different `CLAUDE_CONFIG_DIR` before you approve this cleanup. purger finds open sessions only in the folder that `CLAUDE_CONFIG_DIR` names for purger, or in `~/.claude` when the variable is not set. It can remove the temp folder of an idle session that uses a different folder.

### Reset simulators

With `--dangerous`, the `simulators` plugin offers to erase the apps, data, and settings in your simulator devices. The devices stay in Xcode. purger leaves out a device that is running and a device that holds less than 100 MB. purger names each device before you approve the reset.

To keep other devices, list their names or patterns in `keep`. purger never resets those devices, and never removes them when the installed Xcode cannot run them.

```toml
[plugins.simulators]
# Device names or patterns that purger never resets or removes. Upper and lower case must match.
# Env var: PURGER_SIMULATORS__KEEP
keep = ["iPhone 17 Pro", "Screenshots *"]
```

Run `purger clean simulators --dangerous --dry-run -v` to see the devices before you reset them.

## Risk tiers

Each cleanup action has one tier. The tier controls how purger asks for confirmation.

| Tier        | Meaning                                                                               | Confirmation                                                              |
| ----------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| `safe`      | The tool rebuilds the cache cheaply and automatically.                                | Selected when the clean screen opens.                                     |
| `caution`   | The rebuild is slow or a large download, or leftovers such as old logs are lost.      | You select each one.                                                      |
| `dangerous` | The action can destroy data that cannot be recreated, or it removes a complete cache. | Shown only with `--dangerous`. You select each one and answer a question. |

For tools that can report their cache folder, such as npm, uv, and Homebrew, purger asks for that folder before it offers a cache cleanup. purger skips the cleanup and shows the reason if the tool does not report one absolute path, or if the folder is or contains your home folder.

The `--yes` flag approves only `safe` actions. A `caution` or `dangerous` action never runs unless a person selects it on the clean screen or answers yes to its question.

> **Warning:** Docker `volumes` is a `dangerous` action. It deletes every volume that no container uses, which includes the data of local databases.

## Use purger in scripts and agents

Add `--json` to a command to get exactly one JSON document on stdout. Every document has `"schema_version": 1`, and every size is an integer number of bytes.

```bash
purger info --json
purger clean --json --yes
```

`purger clean --json` never prompts. With `--yes`, it runs the `safe` actions only. It reports each `caution` and `dangerous` action as `declined`. Without a terminal, purger applies the same rules.

Each entry in `skipped` has a `reason`: `platform`, `missing_binary`, `unavailable`, `disabled`, or `not_configured`. The `disabled` reason means the `skip` setting in the config file turned the plugin off. The `not_configured` reason means the plugin needs a setting, such as search paths, that the config file does not provide.

The help pages give the full document shape and the status values:

```bash
purger info --help
purger clean --help
```

## Exit codes

Both commands use these exit codes:

| Code  | Meaning                                                                                                         |
| ----- | --------------------------------------------------------------------------------------------------------------- |
| `0`   | Success. This includes a run where you declined every action.                                                   |
| `1`   | An action that you approved failed. Only `purger clean` uses this code.                                         |
| `2`   | A usage error, such as an unknown plugin name, an invalid config file or `PURGER_*` variable, or a run as root. |
| `130` | You pressed Ctrl-C.                                                                                             |

## Contributing

To build purger, run the tests, or add a plugin, read [CONTRIBUTING.md](CONTRIBUTING.md).

## License

purger is available under the [MIT License](LICENSE).
