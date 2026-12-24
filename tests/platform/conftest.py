import os

import pytest

from run_system import simulation_service


@pytest.fixture(scope="session", autouse=True)
def simulator():
    with simulation_service(os.getenv("TEST_SIMULATION_URL")) as url, pytest.MonkeyPatch.context() as env:
        env.setenv("SIMULATION_URL", url)
        import asyncio
        from backend.simulation.client import discover
        asyncio.run(discover())
        yield url
