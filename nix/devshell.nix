# Mapground's own devshell module. It defines the options
# devshell.packages and devshell.shellHook and builds devShells.default.
# Projects that need a stack import this module and add their tools and
# start-up lines through those options; only this module builds
# devShells.default, so a change here reaches every stack.
#
# Copied from the owner's devshell templates so that the flake carries the
# shell itself and needs no path outside the repository.
{ lib, ... }:
{
  perSystem =
    { config, pkgs, ... }:
    {
      options.devshell = {
        packages = lib.mkOption {
          type = lib.types.listOf lib.types.package;
          default = [ ];
          description = "Packages of the default devshell. Each stack adds its own.";
        };

        shellHook = lib.mkOption {
          type = lib.types.lines;
          default = "";
          description = "Shell lines that run at the start of the devshell, after the lines of the base.";
        };
      };

      config = {
        devshell.packages = with pkgs; [
          figlet
          jujutsu
          # go
          # python3
        ];

        devShells.default = pkgs.mkShell {
          inherit (config.devshell) packages;

          # The banner takes the folder name at shell start: `self.outPath`
          # is the store copy of the flake ("<hash>-source"), not the project.
          # The agent workspaces of agent-ws live in .ws/<name>; list them so
          # that finished agent work is not forgotten.
          shellHook = ''
            figlet -f slant "$(basename "$(git rev-parse --show-toplevel 2>/dev/null || pwd)")"
            if [ -d .ws ] && [ -n "$(ls .ws 2>/dev/null)" ]; then
              echo "Agent workspaces (agent-ws list): $(ls .ws | tr '\n' ' ')"
            fi
          ''
          + config.devshell.shellHook;
        };
      };
    };
}
