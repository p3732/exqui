# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

# Every .ui is listed as an output to only recompile the outdated ones.

ui_blueprint_groups = {
    'controls': [
        'chart_axis_row',
        'chart_series_row',
        'chart_sidebar',
        'chart_slice_row',
        'conditional_sidebar',
        'defined_name_row',
        'filter_condition_row',
        'filter_popover',
        'filter_value_check',
        'format_rule_row',
        'formula_bar',
        'names_sidebar',
        'pivot_function_row',
        'pivot_role_row',
        'pivot_sidebar',
        'scenario_row',
        'scenario_sidebar',
        'selection_indicator',
        'sheet_switcher',
        'sidebar',
    ],
    'dialog': [
        'alt_text_dialog',
        'confirm_unprotect_dialog',
        'crop_dialog',
        'csv_save_dialog',
        'custom_format_dialog',
        'editable_range_row',
        'external_links_dialog',
        'file_changed_dialog',
        'import_report_dialog',
        'link_dialog',
        'linked_file_row',
        'name_dialog',
        'network_links_dialog',
        'note_dialog',
        'picture_border_dialog',
        'preferences_dialog',
        'protect_dialog',
        'reload_dialog',
        'rename_dialog',
        'save_changes_dialog',
        'sort_column_row',
        'sort_dialog',
        'sort_level_row',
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
    'toolbar': [
        'cell_type_button',
        'cell_type_icon',
        'cell_type_row',
        'cells_section',
        'data_section',
        'font_section',
        'insert_section',
        'numbers_section',
        'rules_section',
        'section',
        'section_button',
        'section_menu_entry',
        'text_section',
        'toolbar',
    ],
    'widgets': [
        'border_line_check',
        'font_button',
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
