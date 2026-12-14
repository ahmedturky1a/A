from __future__ import annotations

from fastapi import APIRouter, Depends

from app.modules.skills.loader import get_skill, load_all, validate
from app.modules.tenants.deps import get_current_user

router = APIRouter(prefix="/skills", tags=["skills"])


@router.get("")
def list_skills(_user=Depends(get_current_user)):
    return [s.summary() for s in load_all().values()]


@router.get("/validate")
def validate_skills(_user=Depends(get_current_user)):
    problems = validate()
    return {"count": len(load_all()), "valid": not problems, "problems": problems}


@router.get("/{skill_id}")
def skill_detail(skill_id: str, _user=Depends(get_current_user)):
    s = get_skill(skill_id)
    return {**s.summary(), "inputs": s.inputs, "outputs": s.outputs, "sections": s.sections, "tests": s.tests}
