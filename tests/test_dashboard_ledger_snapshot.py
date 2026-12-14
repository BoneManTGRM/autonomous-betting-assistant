"""One converted ledger per workspace per render, never across visitors."""
import pandas as pd
import pytest

from autonomous_betting_agent import performance_ledger_service as ledger


@pytest.fixture
def reads(monkeypatch):
    calls = []

    def read(workspace):
        calls.append(workspace)
        return pd.DataFrame([{"workspace_id": workspace, "sequence": len(calls)}])

    monkeypatch.setattr(ledger, "_read_legacy_performance_frame", read)
    return calls


def test_repeated_reads_are_isolated_and_scoped(reads):
    with ledger.dashboard_ledger_snapshot():
        first = ledger._legacy_performance_frame("test_01")
        first.loc[0, "sequence"] = 100
        assert ledger._legacy_performance_frame("test_01").iloc[0].sequence == 1
        assert ledger._legacy_performance_frame("public").iloc[0].sequence == 2
        with ledger.dashboard_ledger_snapshot():
            assert ledger._legacy_performance_frame("test_01").iloc[0].sequence == 3
        assert ledger._legacy_performance_frame("test_01").iloc[0].sequence == 1
    with ledger.dashboard_ledger_snapshot():
        assert ledger._legacy_performance_frame("test_01").iloc[0].sequence == 4
    assert reads == ["test_01", "public", "test_01", "test_01"]


def test_interrupted_render_does_not_keep_a_snapshot(reads):
    with pytest.raises(RuntimeError):
        with ledger.dashboard_ledger_snapshot():
            ledger._legacy_performance_frame("test_01")
            raise RuntimeError("rerun")
    assert ledger._legacy_performance_frame("test_01").iloc[0].sequence == 2
    assert ledger._legacy_performance_frame("test_01").iloc[0].sequence == 3


def test_ledger_summary_and_metrics_share_a_single_legacy_read(monkeypatch):
    from autonomous_betting_agent import commercial_platform_tools, proof_center_control_service
    from autonomous_betting_agent.dashboard_ledger_bridge import build_dashboard_from_ledger, dashboard_source_summary
    from unittest.mock import Mock

    load = Mock(return_value=pd.DataFrame())
    monkeypatch.setattr(ledger, 'read_performance_ledger', lambda **kw: pd.DataFrame())
    monkeypatch.setattr(commercial_platform_tools, 'load_persistent_ledger', load)
    with ledger.dashboard_ledger_snapshot():
        summary = dashboard_source_summary('test_01')
        dashboard = build_dashboard_from_ledger('test_01')
        proof_center_control_service.get_dashboard_readiness('test_01')
        assert summary == dashboard['sync_summary']
    load.assert_called_once_with(workspace_id='test_01', active_only=False)
