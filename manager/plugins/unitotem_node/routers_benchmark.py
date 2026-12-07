"""Download of a benchmark report as a JSON file (administrators only)."""
import re

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from routers.login import require_perm
from .system.benchmark import benchmark

router = APIRouter()
ID = re.compile(r'\d{8}T\d{6}Z')


@router.get('/benchmark/report/{report_id}', dependencies=[Depends(require_perm('admin'))])
async def download_report(report_id: str):
    if not ID.fullmatch(report_id):
        raise HTTPException(status_code=404, detail='There is no such report')
    report = benchmark.report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail='There is no such report')
    return JSONResponse(report, headers={'Content-Disposition': f'attachment; filename="unitotem-benchmark-{report_id}.json"'})
