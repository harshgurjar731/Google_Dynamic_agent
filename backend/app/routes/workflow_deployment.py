"""Packages a saved workflow for deployment on another machine or Google Cloud project: a
manifest of its dependencies and a downloadable zip. Nothing is stored — the response is
the only copy of a zip built with the operator's credentials. Kept apart from the large
``routes/workflows.py`` on purpose."""
import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from app.dependencies import get_ai_client
from app.services import workflow_packager
from app.services.workflow_engine import engine
from app.services.workflow_engine.models import DeploymentManifest, DeploymentSetup

router = APIRouter(prefix="/workflows", tags=["workflow-deployment"])


async def _workflow(name: str) -> Any:
    workflow = await asyncio.to_thread(engine.get_workflow, name)
    if workflow is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{name}' not found")
    return workflow


@router.get("/{name}/deployment/manifest", response_model=DeploymentManifest)
async def deployment_manifest(name: str, client: Any = Depends(get_ai_client)) -> DeploymentManifest:
    workflow = await _workflow(name)
    try:
        return await asyncio.to_thread(workflow_packager.build_deployment_manifest, workflow, client)
    except workflow_packager.PackagingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


async def _package(name: str, setup: Optional[DeploymentSetup], client: Any) -> Response:
    workflow = await _workflow(name)
    try:
        manifest = await asyncio.to_thread(workflow_packager.build_deployment_manifest, workflow, client)
        data = await asyncio.to_thread(workflow_packager.build_package_zip, workflow, manifest, setup)
    except workflow_packager.PackagingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="workflow_{name}_deploy.zip"'})


@router.get("/{name}/deployment/package")
async def deployment_package(name: str, client: Any = Depends(get_ai_client)) -> Response:
    return await _package(name, None, client)


@router.post("/{name}/deployment/package")
async def deployment_package_with_setup(name: str, setup: DeploymentSetup,
                                        client: Any = Depends(get_ai_client)) -> Response:
    return await _package(name, setup, client)
