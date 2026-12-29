"""Tests for NotionConnector — Notion API sync connector.

All Notion API calls are mocked; no network access is required.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import List
from unittest.mock import call, patch

import httpx
import pytest

from ultron.connectors._stubs import Document
from ultron.core.registry import ConnectorRegistry

# ---------------------------------------------------------------------------
# Fake API payloads
# ---------------------------------------------------------------------------

_SEARCH_RESPONSE = {
    "results": [
        {
            "id": "page1",
            "object": "page",
            "properties": {"title": {"title": [{"plain_text": "Meeting Notes"}]}},
            "last_edited_time": "2024-03-15T10:00:00.000Z",
            "url": "https://notion.so/page1",
        },
        {
            "id": "page2",
            "object": "page",
            "properties": {"title": {"title": [{"plain_text": "Project Plan"}]}},
            "last_edited_time": "2024-03-16T11:00:00.000Z",
            "url": "https://notion.so/page2",
        },
    ],
    "has_more": False,
}

_BLOCKS_RESPONSE = [
    {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Hello world"}]}},
    {"type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "Section"}]}},
]

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def connector(tmp_path: Path):
    """NotionConnector pointing at a tmp credentials path (no file yet)."""
    from ultron.connectors.notion import NotionConnector  # noqa: PLC0415

    creds_path = str(tmp_path / "notion.json")
    return NotionConnector(credentials_path=creds_path)


# ---------------------------------------------------------------------------
# Test 1 — not connected without a token or credentials file
# ---------------------------------------------------------------------------


def test_not_connected_without_token(connector) -> None:
    """is_connected() returns False when no token and no credentials file exist."""
    assert connector.is_connected() is False


# ---------------------------------------------------------------------------
# Test 2 — connected when token is provided directly
# ---------------------------------------------------------------------------


def test_connected_with_token() -> None:
    """is_connected() returns True when a token is passed directly."""
    from ultron.connectors.notion import NotionConnector  # noqa: PLC0415

    conn = NotionConnector(token="ntn_fake")
    assert conn.is_connected() is True


# ---------------------------------------------------------------------------
# Test 3 — auth_url references notion.so
# ---------------------------------------------------------------------------


def test_auth_url(connector) -> None:
    """auth_url() returns a URL pointing users to the Notion integrations page."""
    url = connector.auth_url()
    assert "notion.so" in url


# ---------------------------------------------------------------------------
# Test 4 — sync yields documents with correct fields (mocked API)
# ---------------------------------------------------------------------------


@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_get_blocks")
def test_sync_yields_documents(
    mock_blocks,
    mock_search,
    connector,
    tmp_path: Path,
) -> None:
    """sync() yields one Document per page with correct metadata."""
    # Write fake credentials so is_connected() returns True
    creds_path = Path(connector._credentials_path)
    creds_path.write_text(json.dumps({"token": "ntn_fake"}), encoding="utf-8")

    mock_search.return_value = _SEARCH_RESPONSE
    mock_blocks.return_value = _BLOCKS_RESPONSE

    docs: List[Document] = list(connector.sync())

    assert len(docs) == 2

    # --- Page 1 ---
    doc1 = next(d for d in docs if d.doc_id == "notion:page1")
    assert doc1.source == "notion"
    assert doc1.doc_type == "document"
    assert doc1.title == "Meeting Notes"
    assert doc1.url == "https://notion.so/page1"
    assert "Hello world" in doc1.content
    assert "## Section" in doc1.content

    # --- Page 2 ---
    doc2 = next(d for d in docs if d.doc_id == "notion:page2")
    assert doc2.title == "Project Plan"
    assert doc2.url == "https://notion.so/page2"

    # Verify the API was called correctly
    mock_search.assert_called_once()
    assert mock_blocks.call_count == 2


# ---------------------------------------------------------------------------
# Test 5 — render_blocks_to_markdown handles various block types
# ---------------------------------------------------------------------------


def test_render_blocks_to_markdown() -> None:
    """_render_blocks_to_markdown converts each block type to the correct markdown."""
    from ultron.connectors.notion import _render_blocks_to_markdown  # noqa: PLC0415

    blocks = [
        {
            "type": "paragraph",
            "paragraph": {"rich_text": [{"plain_text": "Para text"}]},
        },
        {
            "type": "heading_1",
            "heading_1": {"rich_text": [{"plain_text": "H1 Title"}]},
        },
        {
            "type": "heading_2",
            "heading_2": {"rich_text": [{"plain_text": "H2 Title"}]},
        },
        {"type": "heading_3", "heading_3": {"rich_text": [{"plain_text": "H3 Title"}]}},
        {
            "type": "bulleted_list_item",
            "bulleted_list_item": {"rich_text": [{"plain_text": "Bullet point"}]},
        },
        {
            "type": "numbered_list_item",
            "numbered_list_item": {"rich_text": [{"plain_text": "Numbered item"}]},
        },
        {
            "type": "to_do",
            "to_do": {
                "rich_text": [{"plain_text": "Unchecked task"}],
                "checked": False,
            },
        },
        {
            "type": "to_do",
            "to_do": {"rich_text": [{"plain_text": "Checked task"}], "checked": True},
        },
        {
            "type": "code",
            "code": {
                "rich_text": [{"plain_text": "print('hello')"}],
                "language": "python",
            },
        },
        {"type": "quote", "quote": {"rich_text": [{"plain_text": "A wise saying"}]}},
        {"type": "divider"},
    ]

    result = _render_blocks_to_markdown(blocks)

    assert "Para text" in result
    assert "# H1 Title" in result
    assert "## H2 Title" in result
    assert "### H3 Title" in result
    assert "- Bullet point" in result
    assert "1. Numbered item" in result
    assert "- [ ] Unchecked task" in result
    assert "- [x] Checked task" in result
    assert "```" in result
    assert "print('hello')" in result
    assert "> A wise saying" in result
    assert "---" in result


@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_get_blocks")
def test_sync_includes_nested_blocks(mock_blocks, mock_search) -> None:
    """Text in toggles, columns, tables and nested lists is part of the page."""
    from ultron.connectors.notion import NotionConnector  # noqa: PLC0415

    def block(block_type: str, text: str = "", nested_id: str = "", **data) -> dict:
        if text:
            data["rich_text"] = [{"plain_text": text}]
        return {
            "id": nested_id or "leaf",
            "type": block_type,
            "has_children": bool(nested_id),
            block_type: data,
        }

    def row(*cells: str) -> dict:
        return block("table_row", cells=[[{"plain_text": cell}] for cell in cells])

    tree = {
        "page1": [
            block("toggle", "Wi-Fi", "toggle"),
            block("bulleted_list_item", "Fruit", "list"),
            block("column_list", nested_id="columns"),
            block("table", nested_id="table"),
            block("child_page", nested_id="subpage", title="Budget"),
        ],
        "toggle": [block("paragraph", "The password is swordfish.")],
        "list": [block("to_do", "Apples", "apples", checked=True)],
        "apples": [block("bulleted_list_item", "Red ones")],
        "columns": [block("column", nested_id="column")],
        "column": [block("paragraph", "Left column")],
        "table": [row("Name", "Phone"), row("Ann", "555-0100")],
    }
    mock_search.return_value = {"results": _SEARCH_RESPONSE["results"][:1]}
    # A request for the sub-page would raise a KeyError.
    mock_blocks.side_effect = lambda _token, block_id: tree[block_id]

    (doc,) = NotionConnector(token="ntn_fake").sync()

    assert doc.content == (
        "Wi-Fi\n"
        "The password is swordfish.\n"
        "- Fruit\n"
        "   - [x] Apples\n"
        "      - Red ones\n"
        "Left column\n"
        "| Name | Phone |\n"
        "| Ann | 555-0100 |\n"
        "[Page: Budget]"
    )


# ---------------------------------------------------------------------------
# Test 6 — disconnect removes the credentials file
# ---------------------------------------------------------------------------


def test_disconnect(connector, tmp_path: Path) -> None:
    """disconnect() deletes the credentials file."""
    creds_path = Path(connector._credentials_path)
    creds_path.write_text(json.dumps({"token": "ntn_fake"}), encoding="utf-8")
    assert connector.is_connected() is True

    connector.disconnect()

    assert not creds_path.exists()
    assert connector.is_connected() is False


# ---------------------------------------------------------------------------
# Test 7 — mcp_tools returns the two expected tool specs
# ---------------------------------------------------------------------------


def test_mcp_tools(connector) -> None:
    """mcp_tools() returns exactly 2 tools with the required names."""
    tools = connector.mcp_tools()
    names = {t.name for t in tools}
    assert len(tools) == 2
    assert "notion_search_pages" in names
    assert "notion_get_page" in names


# ---------------------------------------------------------------------------
# Test 8 — ConnectorRegistry contains "notion" after import
# ---------------------------------------------------------------------------


def test_registry() -> None:
    """NotionConnector can be registered and retrieved via ConnectorRegistry."""
    from ultron.connectors.notion import NotionConnector  # noqa: PLC0415

    ConnectorRegistry.register_value("notion", NotionConnector)
    assert ConnectorRegistry.contains("notion")
    cls = ConnectorRegistry.get("notion")
    assert cls.connector_id == "notion"


# ---------------------------------------------------------------------------
# Test 9 — Database title extraction and inline child_database block rendering
# ---------------------------------------------------------------------------


def test_extract_page_title_database() -> None:
    """_extract_page_title extracts title from database objects correctly."""
    from ultron.connectors.notion import _extract_page_title  # noqa: PLC0415

    db_obj = {
        "object": "database",
        "title": [{"type": "text", "plain_text": "Tasks Tracker"}],
        "properties": {"Task name": {"type": "title", "title": {}}},
    }
    assert _extract_page_title(db_obj) == "Tasks Tracker"


def test_extract_property_value() -> None:
    """_extract_property_value parses readable strings across Notion properties."""
    from ultron.connectors.notion import _extract_property_value  # noqa: PLC0415

    assert (
        _extract_property_value({"type": "status", "status": {"name": "In progress"}})
        == "In progress"
    )
    assert (
        _extract_property_value({"type": "select", "select": {"name": "High"}})
        == "High"
    )
    assert (
        _extract_property_value(
            {"type": "multi_select", "multi_select": [{"name": "A"}, {"name": "B"}]}
        )
        == "A, B"
    )
    assert (
        _extract_property_value({"type": "date", "date": {"start": "2026-11-11"}})
        == "2026-11-11"
    )
    assert _extract_property_value({"type": "checkbox", "checkbox": True}) == "Yes"
    assert _extract_property_value({"type": "number", "number": 42}) == "42"
    assert (
        _extract_property_value({"type": "people", "people": [{"name": "Alice"}]})
        == "Alice"
    )
    assert _extract_property_value({}) == ""


def test_render_blocks_child_database_and_page() -> None:
    """_render_blocks_to_markdown renders child_database and child_page blocks."""
    from ultron.connectors.notion import _render_blocks_to_markdown  # noqa: PLC0415

    blocks = [
        {"type": "child_database", "child_database": {"title": "Tasks Tracker"}},
        {"type": "child_page", "child_page": {"title": "Subpage 1"}},
    ]
    md = _render_blocks_to_markdown(blocks)
    assert "## Tasks Tracker" in md
    assert "[Page: Subpage 1]" in md


# ---------------------------------------------------------------------------
# Test 10 — sync handles databases and queries rows
# ---------------------------------------------------------------------------


@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_query_database")
def test_sync_yields_database_document(
    mock_query_db,
    mock_search,
    connector,
    tmp_path: Path,
) -> None:
    """sync() yields a Document for database objects with properties and rows."""
    creds_path = Path(connector._credentials_path)
    creds_path.write_text(json.dumps({"token": "ntn_fake"}), encoding="utf-8")

    mock_search.return_value = {
        "results": [
            {
                "id": "db1",
                "object": "database",
                "title": [{"plain_text": "Tasks Tracker"}],
                "last_edited_time": "2024-03-15T10:00:00.000Z",
                "url": "https://notion.so/db1",
                "properties": {
                    "Status": {"type": "status"},
                    "Task name": {"type": "title"},
                },
            }
        ],
        "has_more": False,
    }
    mock_query_db.return_value = {
        "results": [
            {
                "id": "row1",
                "object": "page",
                "properties": {
                    "Task name": {
                        "type": "title",
                        "title": [{"plain_text": "Finish Project"}],
                    },
                    "Status": {"type": "status", "status": {"name": "In progress"}},
                },
            }
        ]
    }

    docs: List[Document] = list(connector.sync())

    assert len(docs) == 1
    doc = docs[0]
    assert doc.doc_id == "notion:db1"
    assert doc.title == "Tasks Tracker"
    assert "# Tasks Tracker" in doc.content
    assert "## Properties" in doc.content
    assert "Status (status)" in doc.content
    assert "## Rows" in doc.content
    assert "Finish Project" in doc.content
    assert "In progress" in doc.content
    assert doc.metadata.get("object") == "database"
    mock_query_db.assert_called_once_with("ntn_fake", "db1")


def _database_payload():
    return {
        "results": [
            {
                "id": "db1",
                "object": "database",
                "title": [{"plain_text": "Tasks"}],
                "last_edited_time": "2024-03-15T10:00:00.000Z",
                "properties": {},
            }
        ],
        "has_more": False,
    }


def _database_row(title, edited="2024-03-15T10:00:00.000Z"):
    return {
        "object": "page",
        "last_edited_time": edited,
        "properties": {"Name": {"type": "title", "title": [{"plain_text": title}]}},
    }


@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_query_database")
def test_database_rows_are_paginated(mock_query, mock_search, connector):
    Path(connector._credentials_path).write_text(
        '{"token":"ntn_fake"}', encoding="utf-8"
    )
    mock_search.return_value = _database_payload()
    mock_query.side_effect = [
        {
            "results": [_database_row("First page task")],
            "has_more": True,
            "next_cursor": "rows-2",
        },
        {"results": [_database_row("Second page task")], "has_more": False},
    ]

    docs = list(connector.sync())

    assert len(docs) == 1
    assert "First page task" in docs[0].content
    assert "Second page task" in docs[0].content
    assert mock_query.call_args_list == [
        call("ntn_fake", "db1"),
        call("ntn_fake", "db1", cursor="rows-2"),
    ]


@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_query_database")
def test_incremental_sync_refreshes_rows_under_an_old_database(
    mock_query, mock_search, connector
):
    Path(connector._credentials_path).write_text(
        '{"token":"ntn_fake"}', encoding="utf-8"
    )
    mock_search.return_value = _database_payload()
    edited = "2026-11-14T10:00:00.000Z"
    mock_query.return_value = {
        "results": [_database_row("Updated task", edited)],
        "has_more": False,
    }

    docs = list(connector.sync(since=datetime(2026, 11, 1, tzinfo=timezone.utc)))

    assert len(docs) == 1
    assert "Updated task" in docs[0].content
    assert docs[0].timestamp == datetime(2026, 11, 14, 10, tzinfo=timezone.utc)


@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_query_database")
def test_database_query_failure_is_not_reported_as_success(
    mock_query, mock_search, connector
):
    Path(connector._credentials_path).write_text(
        '{"token":"ntn_fake"}', encoding="utf-8"
    )
    mock_search.return_value = _database_payload()
    request = httpx.Request("POST", "https://api.notion.com/v1/databases/db1/query")
    response = httpx.Response(403, request=request)
    mock_query.side_effect = httpx.HTTPStatusError(
        "database query denied", request=request, response=response
    )

    with pytest.raises(httpx.HTTPStatusError, match="database query denied"):
        list(connector.sync())


@pytest.mark.parametrize("cursor", [None, "", "repeat"])
@patch("ultron.connectors.notion._notion_api_search")
@patch("ultron.connectors.notion._notion_api_query_database")
def test_invalid_database_pagination_stops(mock_query, mock_search, cursor, connector):
    Path(connector._credentials_path).write_text(
        '{"token":"ntn_fake"}', encoding="utf-8"
    )
    mock_search.return_value = _database_payload()
    mock_query.return_value = {"results": [], "has_more": True, "next_cursor": cursor}

    with pytest.raises(ValueError, match="pagination cursor"):
        list(connector.sync())
    assert mock_query.call_count <= 2


def test_http_database_query_uses_the_pinned_api_and_cursor(respx_mock):
    from ultron.connectors.notion import _notion_api_query_database

    route = respx_mock.post("https://api.notion.com/v1/databases/db1/query").respond(
        200, json={"results": [], "has_more": False}
    )
    _notion_api_query_database("ntn_fake", "db1", cursor="opaque-cursor")

    request = route.calls[0].request
    assert request.headers["Notion-Version"] == "2022-06-28"
    assert request.headers["Authorization"] == "Bearer ntn_fake"
    assert json.loads(request.content) == {
        "page_size": 100,
        "start_cursor": "opaque-cursor",
    }


def test_http_search_does_not_filter_out_databases(respx_mock):
    from ultron.connectors.notion import _notion_api_search

    route = respx_mock.post("https://api.notion.com/v1/search").respond(
        200, json={"results": [], "has_more": False}
    )
    _notion_api_search("ntn_fake")

    assert "filter" not in json.loads(route.calls[0].request.content)
    assert route.calls[0].request.headers["Notion-Version"] == "2022-06-28"


def _text_block(text: str) -> dict:
    return {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": text}]}}


def test_http_blocks_of_a_long_page_are_paginated(respx_mock):
    from ultron.connectors.notion import _notion_api_get_blocks

    route = respx_mock.get("https://api.notion.com/v1/blocks/page1/children")
    route.side_effect = [
        httpx.Response(
            200,
            json={
                "results": [_text_block("first")],
                "has_more": True,
                "next_cursor": "opaque-cursor",
            },
        ),
        httpx.Response(200, json={"results": [_text_block("last")], "has_more": False}),
    ]

    blocks = _notion_api_get_blocks("ntn_fake", "page1")

    assert blocks == [_text_block("first"), _text_block("last")]
    assert [dict(c.request.url.params) for c in route.calls] == [
        {"page_size": "100"},
        {"page_size": "100", "start_cursor": "opaque-cursor"},
    ]


def test_nested_block_that_is_not_shared_is_left_out(respx_mock):
    from ultron.connectors.notion import _fetch_block_tree

    synced = {"id": "s1", "type": "synced_block", "has_children": True}
    url = "https://api.notion.com/v1/blocks"
    respx_mock.get(f"{url}/page1/children").respond(
        200, json={"results": [synced, _text_block("last")], "has_more": False}
    )
    nested = respx_mock.get(f"{url}/s1/children").respond(404)

    assert _fetch_block_tree("ntn_fake", "page1") == [synced, _text_block("last")]

    nested.respond(500)
    with pytest.raises(httpx.HTTPStatusError):
        _fetch_block_tree("ntn_fake", "page1")


def test_rate_limited_requests_are_tried_again(respx_mock, monkeypatch):
    from ultron.connectors import notion

    waits: List[int] = []
    monkeypatch.setattr(notion.time, "sleep", waits.append)
    empty = httpx.Response(200, json={"results": [], "has_more": False})
    api = "https://api.notion.com/v1"
    limited = httpx.Response(429, headers={"Retry-After": "2"})

    blocks = respx_mock.get(f"{api}/blocks/page1/children")
    blocks.side_effect = [
        limited,
        httpx.Response(200, json={"results": [_text_block("text")], "has_more": False}),
    ]
    assert notion._fetch_block_tree("ntn_fake", "page1") == [_text_block("text")]
    respx_mock.post(f"{api}/search").side_effect = [limited, empty]
    assert notion._notion_api_search("ntn_fake")["results"] == []
    query = respx_mock.post(f"{api}/databases/db1/query")
    query.side_effect = [httpx.Response(429), empty]
    assert notion._notion_api_query_database("ntn_fake", "db1")["results"] == []
    assert waits == [2, 2, 5]


def test_rate_limit_that_does_not_end_is_an_error(respx_mock, monkeypatch):
    from ultron.connectors import notion

    monkeypatch.setattr(notion.time, "sleep", lambda _: None)
    route = respx_mock.get("https://api.notion.com/v1/blocks/page1/children").respond(
        429, headers={"Retry-After": "1"}
    )
    with pytest.raises(httpx.HTTPStatusError):
        notion._notion_api_get_blocks("ntn_fake", "page1")
    assert route.call_count == 4


@pytest.mark.parametrize("cursor", [None, "", "same-cursor"])
def test_invalid_block_pagination_stops(respx_mock, cursor):
    from ultron.connectors.notion import _notion_api_get_blocks

    route = respx_mock.get("https://api.notion.com/v1/blocks/page1/children").respond(
        200, json={"results": [], "has_more": True, "next_cursor": cursor}
    )

    with pytest.raises(ValueError, match="pagination cursor"):
        _notion_api_get_blocks("ntn_fake", "page1")
    assert route.call_count <= 2
