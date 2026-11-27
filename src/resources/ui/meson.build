# Every .ui is listed as an output to only recompile the outdated ones.

ui_blueprint_groups = {
    'controls': [
        'cell_type_button',
        'cell_type_row',
        'filter_popover',
        'formula_bar',
        'selection_indicator',
        'sheet_switcher',
        'toolbar',
    ],
    'dialog': [
        'alt_text_dialog',
        'chart_axis_row',
        'chart_dialog',
        'chart_series_row',
        'chart_slice_row',
        'conditional_dialog',
        'crop_dialog',
        'csv_save_dialog',
        'custom_format_dialog',
        'external_links_dialog',
        'file_changed_dialog',
        'import_report_dialog',
        'link_dialog',
        'names_dialog',
        'note_dialog',
        'picture_border_dialog',
        'pivot_dialog',
        'protect_dialog',
        'rename_dialog',
        'save_changes_dialog',
        'scenario_dialog',
        'sort_dialog',
        'table_dialog',
        'table_options_dialog',
        'text_import_dialog',
        'unprotect_dialog',
        'validation_alert',
        'validation_dialog',
    ],
    'pages': [
        'chart_sheet_view',
        'sheet_view',
    ],
}

ui_blueprint_names = [
    'grid_view',
    'shortcuts-dialog',
    'window',
]
blueprint_files = []
ui_files = []
foreach name : ui_blueprint_names
    blueprint_files += name + '.blp'
    ui_files += name + '.ui'
endforeach

ui_blueprints = [
    custom_target(
        'ui-blueprints',
        input: files(blueprint_files),
        output: ui_files,
        command: [
            blueprint_cmd,
            'batch-compile',
            '@OUTDIR@',
            '@CURRENT_SOURCE_DIR@',
            '@INPUT@',
        ],
    ),
]

foreach group, names : ui_blueprint_groups
    blueprint_files = []
    ui_files = []
    foreach name : names
        blueprint_files += group / name + '.blp'
        ui_files += name + '.ui'
    endforeach
    ui_blueprints += custom_target(
        'ui-blueprints-' + group,
        input: files(blueprint_files),
        output: ui_files,
        command: [
            blueprint_cmd,
            'batch-compile',
            '@OUTDIR@',
            meson.current_source_dir() / group,
            '@INPUT@',
        ],
    )
endforeach
