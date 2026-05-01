"""FastAPI server: upload PDFs → run takeoff → show results.

Pages:
  GET  /                    upload form
  POST /run                 accept files + optional gold xlsx, kick off job
  GET  /jobs/{id}           live status (polls /jobs/{id}/status)
  GET  /jobs/{id}/status    JSON status payload (used by the page)
  GET  /jobs/{id}/results   final results page
  GET  /jobs/{id}/file/...  download an output artifact
"""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import OUTPUT_DIR, ROOT, UPLOAD_DIR
from app.runner import run_takeoff

app = FastAPI(title="Flooring Takeoff — TAKEOFF-52")
app.mount("/static", StaticFiles(directory=str(ROOT / "app" / "static")), name="static")
templates = Jinja2Templates(directory=str(ROOT / "app" / "templates"))


# ---- in-process job tracker -------------------------------------------------
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()


def _set_status(job_id: str, **kwargs) -> None:
    with JOBS_LOCK:
        cur = JOBS.setdefault(job_id, {})
        cur.update(kwargs)


def _job_dir(job_id: str) -> Path:
    return OUTPUT_DIR / job_id


def _safe_artifact(job_id: str, rel: str) -> Path:
    """Resolve a download path, refusing escapes outside the job dir."""
    base = _job_dir(job_id).resolve()
    target = (base / rel).resolve()
    if base not in target.parents and target != base:
        raise HTTPException(status_code=400, detail="invalid path")
    if not target.exists():
        raise HTTPException(status_code=404, detail=f"missing artifact: {rel}")
    return target


# ---- routes -----------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.post("/run")
async def run(
    request: Request,
    project_files: list[UploadFile] = File(...),
    gold_xlsx: UploadFile | None = File(None),
    project_name: str = Form("TAKEOFF-52 Lovesac Corner Shoppes at Stadium"),
) -> RedirectResponse:
    if not project_files:
        raise HTTPException(status_code=400, detail="upload at least one PDF")
    job_id = uuid.uuid4().hex[:10]
    in_dir = UPLOAD_DIR / job_id
    in_dir.mkdir(parents=True, exist_ok=True)

    saved_pdfs: list[Path] = []
    for uf in project_files:
        if not uf.filename:
            continue
        dest = in_dir / Path(uf.filename).name
        dest.write_bytes(await uf.read())
        if dest.suffix.lower() == ".pdf":
            saved_pdfs.append(dest)
    if not saved_pdfs:
        raise HTTPException(status_code=400, detail="no PDF files uploaded")

    gold_path: Path | None = None
    if gold_xlsx and gold_xlsx.filename:
        gold_path = in_dir / "gold.xlsx"
        gold_path.write_bytes(await gold_xlsx.read())

    _set_status(
        job_id,
        status="queued",
        message="queued",
        started_at=time.time(),
        pdfs=[p.name for p in saved_pdfs],
        gold=str(gold_path) if gold_path else None,
        project_name=project_name,
    )

    threading.Thread(target=_run_thread, args=(job_id, saved_pdfs, gold_path, project_name), daemon=True).start()
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


def _run_thread(job_id: str, pdf_paths: list[Path], gold: Path | None, project_name: str) -> None:
    _set_status(job_id, status="running", message="ingesting PDFs…")
    try:
        result = run_takeoff(pdf_paths, job_id, gold_xlsx=gold, project_name=project_name)
        _set_status(job_id, status="done", message="completed", result=result, finished_at=time.time())
    except Exception as e:  # noqa: BLE001
        tb = traceback.format_exc()
        _set_status(job_id, status="error", message=str(e), traceback=tb, finished_at=time.time())


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
async def job_page(request: Request, job_id: str) -> HTMLResponse:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        # job not in memory but maybe already on disk
        if (_job_dir(job_id) / "prediction.json").exists():
            return RedirectResponse(url=f"/jobs/{job_id}/results", status_code=303)
        raise HTTPException(status_code=404, detail="unknown job")
    if job["status"] == "done":
        return RedirectResponse(url=f"/jobs/{job_id}/results", status_code=303)
    return templates.TemplateResponse(
        "running.html",
        {"request": request, "job_id": job_id, "job": job},
    )


@app.get("/jobs/{job_id}/status")
async def job_status(job_id: str) -> JSONResponse:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="unknown job")
    log = ""
    log_path = _job_dir(job_id) / "run.log"
    if log_path.exists():
        log = log_path.read_text()[-2000:]
    return JSONResponse({**{k: v for k, v in job.items() if k != "result"}, "log_tail": log})


@app.get("/jobs/{job_id}/results", response_class=HTMLResponse)
async def job_results(request: Request, job_id: str) -> HTMLResponse:
    pred_path = _job_dir(job_id) / "prediction.json"
    if not pred_path.exists():
        raise HTTPException(status_code=404, detail="results not ready")
    payload = json.loads(pred_path.read_text())

    summary: dict = {}
    summary_path = _job_dir(job_id) / "score_summary.json"
    if summary_path.exists():
        summary = json.loads(summary_path.read_text())

    marked_pngs = sorted((_job_dir(job_id) / "markup").glob("marked_p*.png"))
    return templates.TemplateResponse(
        "results.html",
        {
            "request": request,
            "job_id": job_id,
            "payload": payload,
            "summary": summary,
            "marked_pngs": [p.name for p in marked_pngs],
        },
    )


@app.get("/jobs/{job_id}/file/{rel:path}")
async def job_file(job_id: str, rel: str) -> FileResponse:
    target = _safe_artifact(job_id, rel)
    return FileResponse(target, filename=target.name)


@app.get("/health")
async def health() -> dict:
    return {"ok": True}
