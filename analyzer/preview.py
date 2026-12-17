from analyzer.analyze_blockage import analyze_and_recommend
from analyzer.preview_contract import AnalysisInput, AnalysisResult
from fastapi import APIRouter, Request, Response, HTTPException
from starlette.concurrency import run_in_threadpool

router = APIRouter()


@router.post("/api/v1/analysis/preview", response_model=AnalysisResult, tags=["Diagnostics"])
async def preview(payload: AnalysisInput, request: Request, response: Response) -> dict:
    """Analyze a complete snapshot without dispatching to any TANTRA adapter."""
    if len(await request.body()) > request.app.state.preview_limit:
        raise HTTPException(413, "REQUEST_TOO_LARGE")
    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(analyze_and_recommend, payload.model_dump())
