{
  description = "Development shell";

  inputs = {
    # Unstable so scaffolded dev environments are never outdated.
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-parts.url = "github:hercules-ci/flake-parts";

    # Devshell templates are maintained in the system flake repository.
    # Template updates propagate here via: nix flake update devshell-templates
    devshell-templates.url = "path:/home/one/nixos_system_flake/devshell-templates";
  };

  outputs =
    inputs@{
      flake-parts,
      ...
    }:
    flake-parts.lib.mkFlake { inherit inputs; } {
      systems = [ "x86_64-linux" ];

      imports = [
        inputs.devshell-templates.flakeModules."devshell-base"
      ];

      perSystem =
        { pkgs, lib, ... }:
        {
          packages.default = pkgs.callPackage ./nix/package.nix { };

          devshell.packages =
            [
              (pkgs.python3.withPackages (
                ps: with ps; [
                  pygobject3
                  pycairo
                  numpy
                  scipy
                  contourpy
                  pillow
                  pytest
                ]
              ))
            ]
            ++ (with pkgs; [
              meson
              ninja
              pkg-config
              blueprint-compiler
              gtk4
              libadwaita
              libshumate
              gobject-introspection
              glib
              libjxl
              desktop-file-utils
              appstream
            ]);

          # The devshell is a plain mkShell, so the typelib search path of the
          # GTK stack has to be set here for `import gi` to find Gtk, Adw and
          # Shumate. src/ goes on PYTHONPATH so that pytest finds the package.
          devshell.shellHook = ''
            export GI_TYPELIB_PATH=${
              lib.makeSearchPath "lib/girepository-1.0" (with pkgs; [
                glib
                gobject-introspection
                gtk4
                libadwaita
                libshumate
              ])
            }''${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}
            export PYTHONPATH=$PWD/src''${PYTHONPATH:+:$PYTHONPATH}
          '';
        };
    };
}
