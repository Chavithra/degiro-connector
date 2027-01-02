"""Unit tests for JMESPath queries, presets, tabular coercion, and renderers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from degiro_connector.cli.presets import (
    list_presets_for_command,
    load_user_presets,
    resolve_preset,
)
from degiro_connector.cli.query import OutputFormatError, evaluate_query
from degiro_connector.cli.renderers import (
    normalize_csv_delimiter,
    parse_csv_report,
    render_csv,
    render_json,
    render_table,
)
from degiro_connector.cli.tabular import (
    auto_unwrap,
    format_cell,
    parse_columns_arg,
    select_dataset_columns,
    to_table_dataset,
)

pytestmark = [pytest.mark.cli, pytest.mark.trading]


def test_evaluate_query_basic_and_entries_function() -> None:
    data = {
        "products": [
            {"id": "1", "name": "Apple", "currency": "USD"},
            {"id": "2", "name": "ASML", "currency": "EUR"},
        ],
        "totals": {"freeSpaceNew": 100.0, "totalCash": 250.5},
    }
    res = evaluate_query("products[?currency=='EUR'].{id: id, name: name}", data)
    assert res == [{"id": "2", "name": "ASML"}]

    entries = evaluate_query("entries(totals)", data)
    assert entries == [
        {"key": "freeSpaceNew", "value": 100.0},
        {"key": "totalCash", "value": 250.5},
    ]


def test_evaluate_query_errors() -> None:
    with pytest.raises(OutputFormatError, match="cannot be empty"):
        evaluate_query("   ", {})
    with pytest.raises(OutputFormatError, match="Invalid --query"):
        evaluate_query("products[?invalid ===", {})


def test_presets_wildcard_exact_user_override_and_snapshot_auto(tmp_path: Path) -> None:
    # Wildcard matching for products.search.*
    stock_presets = list_presets_for_command("products.search.stocks")
    assert [p.name for p in stock_presets] == ["summary", "full"]
    assert stock_presets[0].default is True

    # User overrides & custom presets from query_presets.json
    presets_file = tmp_path / "query_presets.json"
    presets_file.write_text(
        json.dumps(
            {
                "products.search.*": {
                    "eur-only": {
                        "description": "EUR products",
                        "query": "products[?currency=='EUR']",
                        "default": True,
                    }
                },
                "products.search.stocks": {
                    "summary": {
                        "description": "Custom stock summary",
                        "query": "products[*].{id: id, name: name}",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    user_presets = load_user_presets(presets_file)
    merged = list_presets_for_command(
        "products.search.stocks", user_presets=user_presets
    )
    by_name = {p.name: p for p in merged}
    assert by_name["summary"].description == "Custom stock summary"
    assert by_name["summary"].default is False
    assert by_name["eur-only"].default is True

    # Unknown preset error lists available choices
    with pytest.raises(OutputFormatError, match="Available presets:"):
        resolve_preset(
            "products.search.stocks",
            preset_name="nonexistent",
            data={},
            use_default=True,
        )

    # account.get-update single-section auto-detection
    single_snap = {"portfolio": {"last_updated": 1, "items": []}, "orders": None}
    auto = resolve_preset(
        "account.get-update",
        preset_name=None,
        data=single_snap,
        use_default=True,
    )
    assert auto is not None and auto.name == "portfolio"

    # account.get-update multi-section ambiguity without --query-preset
    multi_snap = {
        "portfolio": {"last_updated": 1, "items": []},
        "cash_funds": {"last_updated": 1, "items": []},
    }
    with pytest.raises(OutputFormatError, match="portfolio, cash-funds"):
        resolve_preset(
            "account.get-update",
            preset_name=None,
            data=multi_snap,
            use_default=True,
        )


def test_load_user_presets_validation_errors(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.json"
    assert load_user_presets(missing) == {}

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(OutputFormatError, match="Invalid JSON"):
        load_user_presets(bad_json)

    bad_schema = tmp_path / "bad_schema.json"
    bad_schema.write_text(
        json.dumps({"account.get-update": {"x": {"unknown_key": 1}}}),
        encoding="utf-8",
    )
    with pytest.raises(OutputFormatError, match="Invalid preset"):
        load_user_presets(bad_schema)


def test_auto_unwrap_and_all_coercion_shapes() -> None:
    # 1. Wrapper object with single list + scalar metadata
    assert auto_unwrap({"offset": 0, "total": 1, "products": [{"id": 1}]}) == [
        {"id": 1}
    ]
    # 2. ProductInfo-like {"data": {id: {...}}} and single-record {"data": {...}}
    assert auto_unwrap({"data": {"1": {"id": "1", "name": "A"}}}) == {
        "1": {"id": "1", "name": "A"}
    }
    assert auto_unwrap({"data": {"clientId": 1, "currency": "EUR"}}) == {
        "clientId": 1,
        "currency": "EUR",
    }
    # 3. Single flat dict stays dict
    assert auto_unwrap({"a": 1, "b": "x"}) == {"a": 1, "b": "x"}

    # Shape A: list[dict] with heterogeneous keys & numeric alignment inference
    ds_rows = to_table_dataset(
        [{"id": 1, "name": "AAPL", "price": 150.5}, {"id": 2, "currency": "EUR"}]
    )
    assert [c.key for c in ds_rows.columns] == ["id", "name", "price", "currency"]
    assert ds_rows.columns[0].align == "right"
    assert ds_rows.columns[1].align is None
    assert ds_rows.columns[2].align == "right"
    assert ds_rows.rows == ((1, "AAPL", 150.5, None), (2, None, None, "EUR"))

    # Shape B: dict[str, dict] with matching id skips redundant key col
    ds_map_id = to_table_dataset(
        {"331": {"id": "331", "name": "Apple"}, "846": {"id": "846", "name": "ASML"}}
    )
    assert [c.key for c in ds_map_id.columns] == ["id", "name"]
    assert len(ds_map_id.rows) == 2

    # Shape B2: dict[str, dict] without matching id prepends key col
    ds_map_key = to_table_dataset({"EUR": {"val": 10}, "USD": {"val": 20}})
    assert [c.key for c in ds_map_key.columns] == ["key", "val"]
    assert ds_map_key.rows == (("EUR", 10), ("USD", 20))

    # Shape C: single dict (including heterogeneous nested sections) -> (field, value)
    ds_obj = to_table_dataset({"source": "file", "exists": True})
    assert [c.key for c in ds_obj.columns] == ["field", "value"]
    assert ds_obj.rows == (("source", "file"), ("exists", True))

    ds_hetero = to_table_dataset(
        {"settings": {"timeout": 30}, "file": {"path": "/tmp/x", "exists": False}}
    )
    assert [c.key for c in ds_hetero.columns] == ["field", "value"]
    assert ds_hetero.rows[0][0] == "settings"
    assert ds_hetero.rows[1][0] == "file"

    # Shape D: list[list]
    ds_matrix = to_table_dataset([[1, 2], [3]])
    assert [c.key for c in ds_matrix.columns] == ["col_0", "col_1"]
    assert ds_matrix.rows == ((1, 2), (3, None))

    # Shape E: list[scalar]
    ds_scalars = to_table_dataset(["EUR", "USD"])
    assert [c.key for c in ds_scalars.columns] == ["value"]
    assert ds_scalars.rows == (("EUR",), ("USD",))

    # Shape F: scalar
    ds_scalar = to_table_dataset(True)
    assert [c.key for c in ds_scalar.columns] == ["value"]
    assert ds_scalar.rows == ((True,),)

    # Shape G: empty
    ds_empty = to_table_dataset([])
    assert ds_empty.columns == ()
    assert ds_empty.rows == ()


def test_columns_selection_and_cell_formatting() -> None:
    assert parse_columns_arg("id, name , ") == ("id", "name")
    with pytest.raises(OutputFormatError, match="cannot be empty"):
        parse_columns_arg(" , ")

    ds = to_table_dataset(
        [{"id": 1, "name": "Apple", "price": 10.5}],
        selected_columns=["PRICE", "id"],
    )
    assert [c.key for c in ds.columns] == ["price", "id"]
    assert ds.rows == ((10.5, 1),)

    with pytest.raises(OutputFormatError, match="Unknown column"):
        select_dataset_columns(ds, ["missing_col"])

    assert format_cell(None) == ""
    assert format_cell(True) == "true"
    assert format_cell(False) == "false"
    assert format_cell({"EUR": -12.5}) == '{"EUR":-12.5}'
    assert format_cell([1, 2]) == "[1,2]"


def test_renderers_table_csv_json_and_csv_report() -> None:
    ds = to_table_dataset(
        [
            {"id": 1, "name": "Apple, Inc.", "active": True, "pl": {"EUR": 12.5}},
            {"id": 2, "name": "ASML", "active": False, "pl": None},
        ]
    )

    # Plain ASCII table has no ANSI escapes
    plain = render_table(ds, styled=False)
    assert "\x1b[" not in plain
    assert "Apple, Inc." in plain
    assert '{"EUR":12.5}' in plain

    # Empty dataset table
    assert render_table(to_table_dataset([]), styled=False) == "(no rows)\n"
    assert render_table(to_table_dataset([]), styled=False, no_header=True) == ""

    # CSV default comma + quoting
    csv_out = render_csv(ds)
    assert csv_out == (
        "id,name,active,pl\n"
        '1,"Apple, Inc.",true,"{""EUR"":12.5}"\n'
        "2,ASML,false,\n"
    )

    # CSV semicolon delimiter + --no-header
    csv_semi = render_csv(ds, delimiter=";", no_header=True)
    assert csv_semi.splitlines()[0].startswith("1;Apple, Inc.;true;")

    # Tab delimiter normalization and invalid delimiter error
    assert normalize_csv_delimiter("tab") == "\t"
    assert normalize_csv_delimiter("\\t") == "\t"
    with pytest.raises(OutputFormatError, match="single character"):
        normalize_csv_delimiter("::")

    # JSON renderer
    assert json.loads(render_json({"a": 1}, pretty_json=False)) == {"a": 1}

    # parse_csv_report
    rep_ds = parse_csv_report("Date,Product,Amount\n2026-01-01,AAPL,100\n\n")
    assert [c.key for c in rep_ds.columns] == ["Date", "Product", "Amount"]
    assert rep_ds.rows == (("2026-01-01", "AAPL", "100"),)


def test_unit8_presets_tabular_and_csv_edge_cases(tmp_path: Path) -> None:
    from degiro_connector.cli.presets import load_user_presets

    # Disallowed CSV delimiters
    for bad_delim in ('"', "\n", "\r"):
        with pytest.raises(OutputFormatError):
            normalize_csv_delimiter(bad_delim)

    # UTF-8 BOM stripped and wide ragged CSV rows preserved
    bom_csv = "\ufeffDate,Amount\n2026-01-01,10,extra\n2026-01-02\n"
    rep_ds = parse_csv_report(bom_csv)
    assert [c.key for c in rep_ds.columns] == ["Date", "Amount", "col_2"]
    assert rep_ds.rows == (
        ("2026-01-01", "10", "extra"),
        ("2026-01-02", "", ""),
    )

    # Dict-of-dicts with inner "key" field does not overwrite inner data
    ds = to_table_dataset(
        {
            "rowA": {"key": "inner-1", "val": 10},
            "rowB": {"key": "inner-2", "val": 20},
        }
    )
    assert [c.key for c in ds.columns] == ["_key", "key", "val"]
    assert ds.rows == (("rowA", "inner-1", 10), ("rowB", "inner-2", 20))

    # User presets reject name spoofing, invalid JMESPath, and directory OSError
    spoof_file = tmp_path / "spoof.json"
    spoof_file.write_text(
        json.dumps({"orders.get-history": {"safe": {"name": "other", "query": "data"}}})
    )
    with pytest.raises(OutputFormatError, match="cannot override name"):
        load_user_presets(spoof_file)

    bad_jmes = tmp_path / "bad_jmes.json"
    bad_jmes.write_text(
        json.dumps({"orders.get-history": {"broken": {"query": "data[invalid"}}})
    )
    with pytest.raises(OutputFormatError, match="Invalid JMESPath"):
        load_user_presets(bad_jmes)

    # Directory path raises OutputFormatError (not raw OSError)
    with pytest.raises(OutputFormatError):
        load_user_presets(tmp_path)
