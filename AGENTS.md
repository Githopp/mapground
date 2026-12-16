# Agent Instructions

## Project

Mapground is a GNOME app (Python 3, PyGObject, GTK4, libadwaita, Meson, Nix) that makes wallpapers from the
contours and the streets around a place. `PLAN.md` is the product spec.

Layout: `src/mapground/` is the Python package. Pure-logic modules there (tiles, contours, colors, output) must
not import Gtk, Adw or Shumate; only GLib and Gio are allowed. The UI is `src/mapground/main.py`,
`src/mapground/window.py` and the `*.blp` blueprints, which are compiled to `window.ui` and packed into
`mapground.gresource`.

Commands: tests `nix develop -c pytest -q`; build `jj st && nice -n 19 nix build`; run `nix run`.

## Version Control: jj

This project uses jj (Jujutsu) together with Git. jj and Git share the folder ("colocated"): `.jj` and `.git` are
both present. Use `jj` for all version-control work. Use `git` only to read, for example `git log` or `git show`.

Words:

- **Change**: one unit of work, like a Git commit. The change ID (letters such as `kmlzqvop`) stays the same when the
  change is edited. The commit ID (a hash) changes with each edit.
- **`@`**: the change of the working copy. jj has no staging area: every file in the folder is part of `@`.
- **`@-`**: the parent of `@`.
- **Snapshot**: each jj command first saves the files of the folder into `@`.

Do one task like this:

1. Run `jj st`. It shows `@`, its parent, and the changed files.
2. If `@` already has work that is not part of your task, start a new change: `jj new`.
3. Edit the files.
4. Run `jj st` and `jj diff`, and check your work.
5. Describe the change: `jj describe -m "<message>"` (form below).
6. Run `jj new`, so the next step starts in a new, empty change.

Make one change for each coherent step. Use this form for the description:

```text
<short summary in one line>

Two or three sentences: what changed and why.

Agent: <your name, for example claude, pi or vibe>
```

`Agent:` is a trailer. Put it in the last paragraph, together with other trailers (for example `Co-Authored-By:`),
and put no other text there.

Commands that only read:

```bash
jj log                    # the history; @ is the working copy
jj show <change>          # one change with its diff
jj diff -r <change>       # only the diff
jj op log                 # every jj operation; jj undo goes back one
```

To take back your last jj command, run `jj undo`.

Do not:

- push (`jj git push`, `git push`). Only the owner pushes.
- create, move, or delete bookmarks (`jj bookmark ...`).
- rebase, squash, split, abandon, or edit changes that you did not make for this task.
- run `git commit`, `git add`, `git checkout`, `git switch`, `git reset`, or `git stash`. They confuse jj.
- resolve conflicts in changes of other people. jj records a conflict in the change; tell the owner about it.

## Agent Workspaces (agent-ws)

The owner can start you with `agent-ws`. Then you work in a jail, in the jj workspace `<project>/.ws/<name>`. The
environment variable `AGENT_WS_NAME` contains the name. In a workspace:

- You can write only to the workspace folder. The project folder, other workspaces, and `~/projects` are not visible.
  jj and Git work, because the jail also binds the `.jj` and `.git` folders of the project.
- Your changes are yours alone. The owner takes them over later with `agent-ws land <name>`.
- Do not change the working copy of another workspace (`<name>@` in `jj log`).
- jj can show the warning "Per-repo config not found" in the jail. Ignore it.

## Tools: Get Them With Nix

The devshell (`flake.nix`, loaded by direnv) has only a few tools. Do not add a tool to the devshell for your own
task. Get the tool for one command with Nix:

```bash
nix shell nixpkgs#<package> -c <command> [arguments]   # run one command with the package
nix run nixpkgs#<package> -- [arguments]               # run the main program of the package
nix search nixpkgs <word>                              # find the name of a package
nix shell nixpkgs#ripgrep nixpkgs#jq -c sh -c '...'    # several packages for one command
```

- On the computers of the owner, `nixpkgs` is the pinned nixpkgs of the system, and unfree packages are allowed.
  Unfree packages (for example `vscode`) need no extra flag.
- The name of a program can be different from the name of its package. Find the programs of a package with
  `ls "$(nix build --no-link --print-out-paths nixpkgs#<package>)/bin"`.
- Run a tool of the devshell without direnv: `nix develop -c <command>`.
- Add a tool to the devshell only when the project always needs it (for example its compiler), and only when the task
  asks for it. Add it to the list `packages` in the project part at the top of `flake.nix`:

  ```nix
  packages = [ pkgs.<package> ];
  ```

- `flake.nix` has two parts. The project part at the top (`packages`, `projectHook`, `commands`, `versions`) belongs
  to this project. When the project gets a new main command (test, build, run), add it to `commands`. The banner part
  below it is the same in every project of the owner: do not change it for a task.
- The banner prints only when direnv loads the shell in a terminal. `nix develop -c <command>` prints no banner, and
  `projectHook` must write nothing to stdout, so the output of your commands stays clean.

## Nix and New Files

- Nix reads this flake through Git. A new file is visible to Nix only after a jj command (for example `jj st`) has
  added it to the change. Run `jj st` before a `nix` command when you have created files.
- `flake.lock` pins the inputs. Do not run `nix flake update` unless the task asks for it.
- Run long builds with `nice -n 19`, so the computer stays usable.
