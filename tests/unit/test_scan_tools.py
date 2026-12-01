import logging
from pathlib import Path

import pytest

from ripple.scanner.repo_scanner import ScanError
from ripple.services import InMemoryServices, ScanInProgress, ServiceStatus
from ripple.tools._common import ToolStatus
from ripple.tools.scan_tools import STORE_UNAVAILABLE, get_status, run_rescan, run_scan

FIXTURE = Path(__file__).parents[1] / "fixtures" / "sample_fastapi_repo"


def test_scan_returns_the_summary_without_the_server_path():
    r = run_scan(InMemoryServices(repo_path=FIXTURE))
    assert r.status is ToolStatus.OK
    assert r.summary is not None
    assert r.summary.files_scanned == 13
    assert r.summary.repo_path == "sample_fastapi_repo"


def test_a_scan_already_running_is_a_result_not_an_error():
    class Busy(InMemoryServices):
        def scan(self):
            raise ScanInProgress()

    r = run_scan(Busy())
    assert r.status is ToolStatus.SCAN_IN_PROGRESS and r.summary is None


def test_scan_errors_propagate_for_the_tool_layer_to_raise():
    with pytest.raises(ScanError):
        run_scan(InMemoryServices())


def test_status_of_an_unscanned_graph_points_at_scan_repo():
    s = get_status(InMemoryServices(repo_path=FIXTURE))
    assert (s.store, s.store_ok, s.graph_empty, s.repo) == (
        "memory",
        True,
        True,
        "sample_fastapi_repo",
    )
    assert s.message is not None and "scan_repo" in s.message


def test_status_after_a_scan():
    services = InMemoryServices(repo_path=FIXTURE)
    run_scan(services)
    s = get_status(services)
    assert not s.graph_empty and s.message is None
    assert (sum(s.nodes.values()), sum(s.edges.values())) == (48, 81)
    assert s.last_scan is not None and s.last_scan_at is not None
    assert s.last_scan.files_scanned == 13
    assert s.last_scan.repo_path == "sample_fastapi_repo"
    assert s.last_scan_at.endswith("+00:00")


def test_status_hides_the_store_error_from_the_client_and_logs_it(caplog):
    detail = "connection refused: bolt://db.internal:7687"

    class Down(InMemoryServices):
        def status(self):
            return ServiceStatus(
                store="neo4j",
                store_ok=False,
                store_error=detail,
                repo="r",
                scanning=False,
                nodes={},
                edges={},
                last_scan=None,
                last_scan_at=None,
            )

    with caplog.at_level(logging.WARNING):
        s = get_status(Down())

    assert s.store_ok is False and s.store_error == STORE_UNAVAILABLE
    assert "db.internal" not in s.model_dump_json()
    assert "db.internal" in caplog.text
    assert s.message is None


def test_rescan_returns_the_summary_without_the_server_path():
    r = run_rescan(InMemoryServices(repo_path=FIXTURE))
    assert r.status is ToolStatus.OK
    assert r.summary is not None
    assert r.summary.repo_path == "sample_fastapi_repo"
    assert (r.summary.files_added, r.summary.files_unchanged) == (13, 0)
    # the in-memory graph started empty, so everything is new
    assert r.summary.graph_delta["nodes_added"] == 48
    assert r.summary.graph_delta["edges_added"] == 81
    assert r.message is None


def test_a_rescan_with_nothing_new_says_so():
    services = InMemoryServices(repo_path=FIXTURE)
    run_rescan(services)
    again = run_rescan(services)
    assert again.summary is not None and again.summary.files_unchanged == 13
    assert again.message is not None and "already matches" in again.message


def test_a_rescan_already_running_is_a_result_not_an_error():
    class Busy(InMemoryServices):
        def rescan(self):
            raise ScanInProgress()

    r = run_rescan(Busy())
    assert r.status is ToolStatus.SCAN_IN_PROGRESS and r.summary is None


def test_rescan_errors_propagate_for_the_tool_layer_to_raise():
    with pytest.raises(ScanError):
        run_rescan(InMemoryServices())


def test_scan_summary_uses_the_services_repo_name():
    class Named(InMemoryServices):
        def repo_name(self):
            return "ripple-mcp"

    r = run_scan(Named(repo_path=FIXTURE))
    assert r.summary.repo_path == "ripple-mcp"
