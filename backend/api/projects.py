from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette._utils import get_route_path

from backend.api import configs, detectors, datasets, desk
from backend.core import STATIC
from backend.projects import ProjectEdit, Workspaces


class ProjectRouter:
    def __init__(self, workspaces):
        self.workspaces = workspaces

    async def __call__(self, scope, receive, send):
        project_id, slash, tail = get_route_path(scope).removeprefix("/").partition("/")
        try:
            project = await self.workspaces.runtime(project_id)
        except HTTPException as exc:
            await JSONResponse({"detail": exc.detail}, status_code=exc.status_code)(scope, receive, send)
            return
        if not slash:
            await RedirectResponse(f"/projects/{project_id}/", status_code=302)(scope, receive, send)
            return
        path = "/" + tail
        child_scope = {**scope, "path": path, "root_path": "", "app_root_path": ""}
        if path == "/api/stream":
            # Live read-only streams don't hold an experiment open when it is deleted.
            await project(child_scope, receive, send)
            return
        counts = self.workspaces.in_flight
        counts[project_id] = counts.get(project_id, 0) + 1
        try:
            await project(child_scope, receive, send)
        finally:
            counts[project_id] -= 1
            if not counts[project_id]:
                del counts[project_id]


def create_workspace_app(legacy, *, agent=None, **options):
    catalog = Workspaces(legacy, agent=agent, **options)
    app = FastAPI(title="遥测实验控制台", lifespan=catalog.lifespan)

    detectors.register_legacy(app, catalog.registry.legacy)
    detectors.register(app, catalog.registry)
    configs.register(app, catalog)
    datasets.register(app, catalog)
    desk.register(app, catalog)

    @app.get("/algorithms", include_in_schema=False)
    def algorithm_page():
        return HTMLResponse((STATIC / "detectors" / "algorithms.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    def home():
        return HTMLResponse((STATIC / "projects" / "projects.html").read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-cache"})

    @app.get("/api/projects")
    async def list_projects():
        return catalog.list_projects()

    @app.post("/api/projects", status_code=201)
    async def add_project(edit: ProjectEdit):
        return catalog.add_project(edit)

    @app.get("/api/projects/{project_id}")
    async def get_project(project_id: str):
        return catalog.get_project(project_id)

    @app.put("/api/projects/{project_id}")
    async def edit_project(project_id: str, edit: ProjectEdit):
        return catalog.edit_project(project_id, edit)

    @app.delete("/api/projects/{project_id}", status_code=204)
    async def delete_project(project_id: str):
        await catalog.delete(project_id)
        return Response(status_code=204)

    app.mount("/projects", ProjectRouter(catalog))

    async def legacy_workspace(scope, receive, send):
        child = await catalog.runtime("legacy")
        await child(scope, receive, send)

    app.mount("/", legacy_workspace)
    return app
