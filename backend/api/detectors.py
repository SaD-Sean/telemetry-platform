from fastapi import Response

from backend.detectors.legacy.plans import Algorithm, Device, Plan
from backend.detectors.registry import Registration, System


def register(app, registry):
    @app.post("/api/detector-devices", status_code=201)
    async def register_device(item: Registration):
        return registry.register_device(item)

    @app.get("/api/detection-systems")
    async def devices():
        return registry.devices()

    @app.post("/api/detector-devices/{endpoint}/algorithms", status_code=201)
    async def create(endpoint: str, item: System):
        return registry.register_algorithm(endpoint, item)


def register_legacy(app, legacy):
    """Compatibility endpoints for existing agent and scheme projects."""
    @app.put("/api/detector-devices")
    async def device(item: Device):
        return legacy.device(item)

    @app.post("/api/detector-devices/sync")
    async def sync(endpoint: str):
        return await legacy.sync(endpoint)

    @app.get("/api/schemes")
    async def schemes():
        return legacy.schemes()

    @app.post("/api/schemes", status_code=201)
    async def create(item: Plan):
        return legacy.create(item)

    @app.get("/api/algorithms")
    async def algorithms():
        return legacy.algorithms()

    @app.post("/api/algorithms", status_code=201)
    async def add(item: Algorithm):
        return legacy.add(item)

    @app.put("/api/algorithms/{key}")
    async def edit(key: str, item: Algorithm):
        return legacy.edit(key, item)

    @app.delete("/api/algorithms/{key}", status_code=204)
    async def remove(key: str):
        legacy.remove(key)
        return Response(status_code=204)
