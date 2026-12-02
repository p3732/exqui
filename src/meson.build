# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()
moduledir = pkgdatadir / 'exqui'

blueprint_cmd = find_program('blueprint-compiler')

subdir('resources')

conf = configuration_data()
py_installation = python.find_installation('python3')
py_version = py_installation.language_version()
if not py_version.version_compare('>= 3.14')
    error('Python >= 3.14 is required, found ' + py_version)
endif
conf.set('PYTHON', py_installation.full_path())
conf.set('VERSION', meson.project_version())
conf.set('localedir', get_option('prefix') / get_option('localedir'))
conf.set('pkgdatadir', pkgdatadir)

configure_file(
    input: 'exqui.in',
    output: 'exqui',
    configuration: conf,
    install: true,
    install_dir: get_option('bindir'),
    install_mode: 'r-xr-xr-x',
)

# Windows bundle entry point
if host_machine.system() == 'windows'
    configure_file(
        input: 'exqui-windows.py.in',
        output: 'exqui-windows.py',
        configuration: conf,
        install: true,
        install_dir: pkgdatadir,
    )
endif

exqui_sources = [
    '__init__.py',
    'app.py',
    'startup.py',
]

install_data(exqui_sources, install_dir: moduledir)

foreach subpackage : ['core', 'ui']
    install_subdir(
        subpackage,
        install_dir: moduledir,
        exclude_directories: [
            '__pycache__',
            'formula/__pycache__',
            'evaluation/__pycache__',
            'evaluation/functions/__pycache__',
        ],
    )
endforeach
