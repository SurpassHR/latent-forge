"""Prompt template endpoints."""

from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..schemas import PromptTemplateIn, PromptTemplatePatchIn
from ..services import prompt_templates

router = APIRouter(prefix="/api/prompt-templates", tags=["prompt-templates"])


@router.get("")
def list_prompt_templates() -> dict:
    return {"templates": prompt_templates.list_templates()}


@router.post("")
def create_prompt_template(body: PromptTemplateIn) -> dict:
    try:
        return prompt_templates.create_template(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{template_id}")
def update_prompt_template(template_id: str, body: PromptTemplatePatchIn) -> dict:
    try:
        return prompt_templates.update_template(template_id, body.model_dump(exclude_none=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{template_id}")
def delete_prompt_template(template_id: str) -> dict:
    try:
        return {"deleted": prompt_templates.delete_template(template_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{template_id}/image")
async def upload_prompt_template_image(template_id: str, image: UploadFile = File(...)) -> dict:
    data = await image.read()
    try:
        return prompt_templates.save_example_image(
            template_id, data, filename=image.filename or "example.png"
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{template_id}/image")
def serve_prompt_template_image(template_id: str):
    try:
        path = prompt_templates.resolve_example_image(template_id)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path)


@router.delete("/{template_id}/image")
def delete_prompt_template_image(template_id: str) -> dict:
    try:
        return prompt_templates.delete_example_image(template_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
