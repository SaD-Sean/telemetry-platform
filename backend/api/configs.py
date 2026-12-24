from backend.configs.versions import Archive, ConfigVersions


def register(app, catalog):
    service = ConfigVersions(catalog)
    path = "/api/projects/{project}/configs"

    @app.get(path)
    async def versions(project: str):
        return service.versions(project)

    @app.post(path, status_code=201)
    async def archive(project: str, item: Archive):
        return service.archive(project, item)

    @app.post(path + "/device")
    async def read_device(project: str, system_id: str):
        return await service.read_device(project, system_id)

    @app.get(path + "/{key}")
    async def detail(project: str, key: str, compare: str | None = None):
        return service.detail(project, key, compare)

    @app.put(path + "/{key}/active")
    async def activate(project: str, key: str):
        return service.activate(project, key)
