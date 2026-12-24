"""Exercise the service contract without importing simulator code."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import core as contract
from backend.simulation import client as simulation_client
from backend.detectors.websocket import stream_inputs
from backend.evaluation.worker import Experiments
from backend.detectors.legacy.plans import catalog_channels
from backend.api.projects import create_workspace_app
from test_projects import request


def test_new_device_and_offline_metadata(tmp_path, monkeypatch):
    import json
    name = "thermistor"
    meta = dict(label="Temperature", channels=["celsius"], default_rate_hz=4, unit="degC",
                groups=[dict(channels=[dict(id="celsius", unit="degC", label="T")])],
                defaults=dict(sensor=name, sample_rate_hz=4, bias=2.5))
    catalog = {**contract.DEVICES, name: meta}
    store = Experiments(tmp_path, "http://esa.example")
    app = create_workspace_app(store)
    before = contract.DEVICES.copy()

    async def run():
        async with app.router.lifespan_context(app):
            monkeypatch.setattr(simulation_client, "fetch", lambda path: json.dumps(catalog).encode())
            code, devices = await request(app, "/api/devices")
            assert code == 200 and devices[name]["defaults"]["bias"] == 2.5
            _, state = await request(app, "/api/state?sensor=" + name)
            assert state["settings"]["sample_rate_hz"] == 4
            assert stream_inputs({name: 4})[0]["channels"]["celsius"]["unit"] == "degC"
            assert "thermistor.celsius" in catalog_channels()
            assert (await request(app, "/api/state?sensor=unknown"))[0] == 422
            store.register(SimpleNamespace(run_id="test", epoch=0, backend="test",
                                           settings=contract.Settings(**state["settings"])), "test")
            catalog[name]["channels"] = ["broken"]
            with pytest.raises(HTTPException) as error:
                await simulation_client.discover()
            assert error.value.status_code == 502
            assert contract.DEVICES[name]["channels"] == ["celsius"]
        contract.DEVICES.clear()
        store.open()
        try:
            assert store.channels(store.session("test"))[0]["unit"] == "degC"
        finally:
            store.close()
    try:
        asyncio.run(run())
    finally:
        contract.DEVICES.clear()
        contract.DEVICES.update(before)


def test_simulator_validates_model_parameters(tmp_path):
    async def run():
        app = create_workspace_app(Experiments(tmp_path, "http://esa.example"))
        async with app.router.lifespan_context(app):
            bad = dict(sensor="battery", battery_speed=0)
            assert (await request(app, "/api/run", "POST", bad))[0] == 422
            assert (await request(app, "/api/agent/run", "POST", dict(sensors=["battery"], settings=bad)))[0] == 422
            assert (await request(app, "/api/state?sensor=battery"))[1]["status"] == "idle"
    asyncio.run(run())
