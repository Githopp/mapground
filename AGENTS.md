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

## Agent Workspaces (jjin)

The owner can start you with `jjin`. Then you work in a jail, in the jj workspace `<project>/.ws/<name>`. The
environment variable `AGENT_WS_NAME` contains the name. In a workspace:

- You can write only to the workspace folder. The project folder, other workspaces, and `~/projects` are not visible.
  jj and Git work, because the jail also binds the `.jj` and `.git` folders of the project.
- The settings and hooks of Git and jj are read-only, because they can start programs outside of the jail. Do not try to
  change them (`git config`, `git remote add`, `jj config set --repo`): `jjin` puts them back and tells the owner.
- When you end, `jjin` puts your changes into the work of the owner. So end with finished work: describe each change, and
  leave no files that the owner does not need.
- `@-` can be the change "jjin: copy of your open work". It has the unfinished work of the owner, so you see the same
  files as the owner. It does not land: do not edit it, and do not squash into it. jj calls it immutable.
- When jj says that the working copy is stale, the owner has changed what is below your changes. Copy the files that you
  have changed since your last jj command to `/tmp` first. Then run `jj workspace update-stale`, and put them back.
- The owner can start you without a network (`--network=false`). Then Nix cannot get tools either.
- Do not change the working copy of another workspace (`<name>@` in `jj log`).
- jj can show the warning "Per-repo config not found" in the jail. Ignore it.

## Tools: Get Them With Nix

You can use every program of nixpkgs, not only the ones on your `PATH`. Do not say that a tool is missing: get it with
Nix for one command. The devshell (`flake.nix`, loaded by direnv) has only the tools of the project. Do not add a tool to
it for your own task.

```bash
nix shell nixpkgs#<package> -c <command> [arguments]   # run one command with the package
nix run nixpkgs#<package> -- [arguments]               # run the main program of the package
nix search nixpkgs <word>                              # find the name of a package
nix shell nixpkgs#ripgrep nixpkgs#jq -c sh -c '...'    # several packages for one command
nix develop -c <command>                               # run a command in the devshell of this project
```

| Command | Use it for | What it does |
| --- | --- | --- |
| `nix shell` | any other tool; take this one when you are not sure | puts the programs of the packages on the `PATH` |
| `nix run` | a package with one main program | starts that program; fails when the package names none |
| `nix develop -c` | build and test this project | the compilers, variables, and `projectHook` of `flake.nix` |

- On the computers of the owner, `nixpkgs` is the pinned nixpkgs of the system, and unfree packages are allowed.
  Unfree packages (for example `vscode`) need no extra flag.
- The name of a program can be different from the name of its package. Find the programs of a package with
  `ls "$(nix build --no-link --print-out-paths nixpkgs#<package>)/bin"`.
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
