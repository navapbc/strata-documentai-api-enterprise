"""Regression test: the e2e worker_id fixture must say 'local' for serial runs, not 'master'.

xdist's is_xdist_master() is False when distribution is off, so the original remap never fired
for a plain `pytest` run and smoke resources were named `...-master-...`.
"""

from types import SimpleNamespace

import pytest

from tests.e2e.conftest import worker_id as worker_id_fixture

# The fixture is session-scoped and decorated; call the undecorated function.
_worker_id = worker_id_fixture.__wrapped__ if hasattr(worker_id_fixture, "__wrapped__") else None


def _request(workerinput=None):
    config = SimpleNamespace()
    if workerinput is not None:
        config.workerinput = workerinput
    return SimpleNamespace(config=config)


@pytest.mark.skipif(_worker_id is None, reason="cannot unwrap the fixture in this pytest version")
def test_serial_run_maps_master_to_local():
    assert _worker_id is not None
    assert _worker_id(_request()) == "local"


@pytest.mark.skipif(_worker_id is None, reason="cannot unwrap the fixture in this pytest version")
def test_xdist_worker_keeps_its_id():
    assert _worker_id is not None
    assert _worker_id(_request({"workerid": "gw3"})) == "gw3"
