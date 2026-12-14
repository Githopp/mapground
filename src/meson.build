python = import('python').find_installation('python3')
blueprint_compiler = find_program('blueprint-compiler')

blueprints = custom_target('blueprints',
  input: files(
    'mapground/window.blp',
    'mapground/gallery.blp',
    'mapground/preview.blp',
  ),
  output: '.',
  command: [
    blueprint_compiler,
    'batch-compile',
    '@OUTPUT@',
    '@CURRENT_SOURCE_DIR@/mapground',
    '@INPUT@',
  ],
)

gnome.compile_resources('mapground',
  'mapground/mapground.gresource.xml',
  gresource_bundle: true,
  install: true,
  install_dir: pkgdatadir,
  dependencies: blueprints,
)

install_subdir('mapground',
  install_dir: pkgdatadir,
  exclude_files: [
    'mapground.gresource.xml',
    'window.blp',
    'gallery.blp',
    'preview.blp',
  ],
  exclude_directories: ['__pycache__'],
)

configure_file(
  input: 'mapground.in',
  output: 'mapground',
  configuration: {
    'PYTHON': python.full_path(),
    'VERSION': meson.project_version(),
    'pkgdatadir': pkgdatadir,
    'localedir': localedir,
  },
  install: true,
  install_dir: bindir,
  install_mode: 'rwxr-xr-x',
)
