# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

project(
    'exqui',
    version: '0.2.0',
    meson_version: '>= 1.0.0',
    default_options: [
        'warning_level=2',
        'werror=false',
    ],
)

i18n = import('i18n')
gnome = import('gnome')
python = import('python')

application_id = 'io.github.p3732.exqui'

subdir('data')
subdir('src')
subdir('po')

pytest = find_program('pytest', 'pytest-3', required: false)
if pytest.found()
    tests_dir = meson.project_source_root() / 'test'
    # in parallel, split into parts that take about equally long
    codebase = tests_dir / 'codebase'
    evaluation = tests_dir / 'core' / 'evaluation'
    fileio = tests_dir / 'core' / 'fileio'
    pytest_runs = {
        'core-codebase': [codebase],
        'core-evaluation-fileio': [evaluation, fileio],
        'core-other': [
            tests_dir,
            '--ignore',
            codebase,
            '--ignore',
            evaluation,
            '--ignore',
            fileio,
        ],
    }
    foreach name, args : pytest_runs
        test(
            name,
            pytest,
            args: ['-q'] + args,
            workdir: meson.project_source_root(),
            suite: 'unit',
        )
    endforeach
endif

# REUSE license/copyright check
reuse = find_program('reuse', required: false)
if reuse.found()
    test(
        'reuse',
        reuse,
        args: ['--root', meson.project_source_root(), 'lint'],
        suite: 'lint',
    )
endif

# skipped without gtk4-broadwayd
test(
    'ui-smoke',
    find_program('build-aux/run-ui-smoke.sh'),
    args: [
        meson.project_build_root(),
        get_option('prefix') / get_option('datadir') / meson.project_name(),
    ],
    suite: 'ui',
    timeout: 300,
    is_parallel: false,
)

gnome.post_install(
    glib_compile_schemas: true,
    gtk_update_icon_cache: true,
    update_desktop_database: true,
)
