{
  lib,
  python3,
  meson,
  ninja,
  pkg-config,
  wrapGAppsHook4,
  gobject-introspection,
  blueprint-compiler,
  desktop-file-utils,
  appstream,
  glib,
  glib-networking,
  gtk4,
  libadwaita,
  libshumate,
  libjxl,
}:

python3.pkgs.buildPythonApplication rec {
  pname = "mapground";
  version = "0.1.0";
  pyproject = false;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../meson.build
      ../src
      ../data
      ../po
      ../LICENSE
    ];
  };

  nativeBuildInputs = [
    meson
    ninja
    pkg-config
    wrapGAppsHook4
    gobject-introspection
    blueprint-compiler
    desktop-file-utils
    appstream
    glib
  ];

  buildInputs = [
    gtk4
    libadwaita
    libshumate
    glib
    # libsoup needs a TLS backend for the HTTPS tiles of libshumate; wrapGAppsHook4
    # puts the GIO modules, including the TLS module of glib-networking, into the
    # wrapper.
    glib-networking
  ];

  dependencies = with python3.pkgs; [
    pygobject3
    pycairo
    numpy
    scipy
    contourpy
    pillow
  ];

  dontWrapGApps = true;

  preFixup = ''
    makeWrapperArgs+=("''${gappsWrapperArgs[@]}" --prefix PATH : ${lib.makeBinPath [ libjxl ]})
  '';

  meta = {
    description = "Make wallpapers from the contours and streets around you";
    homepage = "https://github.com/Githopp/mapground";
    license = lib.licenses.gpl3Plus;
    platforms = lib.platforms.linux;
    mainProgram = "mapground";
  };
}
