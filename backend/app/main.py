"""FastAPI application: `uvicorn app.main:app` (run from `backend/`)."""
from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from app import errors, excel
from app.auth import require_for_writes, signed_in
from app.db import db_path, init_db
from app.routes import public_router, router

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
log = logging.getLogger("utest.api")

# Starlette spools a whole body before any route sees it, so cap it up front. Only the Excel
# import legitimately sends more (its own limit is excel.MAX_UPLOAD_BYTES, + multipart framing).
MAX_BODY_BYTES = 2_000_000
MAX_IMPORT_BODY_BYTES = excel.MAX_UPLOAD_BYTES + 100_000


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    if "onedrive" in str(db_path().resolve()).lower():
        log.warning("Cơ sở dữ liệu nằm trong OneDrive (%s): OneDrive có thể khóa hoặc đồng bộ "
                    "file đang ghi dở. Nên đặt UTEST_DB ra ngoài OneDrive.", db_path())
    yield


class FrontendFiles(StaticFiles):
    """Makes the browser revalidate every file, so an upgraded UI is never half stale."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    app = FastAPI(title="UTest API", lifespan=lifespan)

    @app.middleware("http")
    async def block_cross_site_writes(request: Request, call_next):
        # Submissions execute uploaded code, and a multipart POST needs no CORS preflight.
        # Only this server's own pages may write: another port on the same host counts as the
        # same "site", so the SameSite cookie alone would not stop it.
        origin = request.headers.get("origin")
        if (request.method not in ("GET", "HEAD", "OPTIONS") and origin
                and urlsplit(origin).netloc != request.headers.get("host")):
            log.warning("blocked cross-origin %s %s from %s",
                        request.method, request.url.path, origin)
            return JSONResponse(
                {"detail": "Không chấp nhận yêu cầu ghi dữ liệu từ trang web khác"}, 403)
        length = request.headers.get("content-length", "")
        limit = MAX_IMPORT_BODY_BYTES if request.url.path.endswith("/testcases/import") else MAX_BODY_BYTES
        if length.isdigit() and int(length) > limit:
            return JSONResponse({"detail": f"Yêu cầu lớn hơn {limit} byte"}, 413)
        if "chunked" in request.headers.get("transfer-encoding", "").lower():
            # Browsers always send Content-Length; a chunked body could grow past the limit.
            return JSONResponse({"detail": "Cần header Content-Length"}, 411)
        return await call_next(request)

    errors.register(app)
    # Fail closed: everything except `public_router` needs a session, even a route whose
    # author declares nothing. Excel routes additionally need `tester` for anything but GET.
    app.include_router(public_router)
    app.include_router(router, dependencies=[Depends(signed_in)])
    app.include_router(excel.router, dependencies=[
        Depends(signed_in), Depends(require_for_writes("tester"))])

    # Mounted last so that /api routes win.
    if FRONTEND_DIR.is_dir():
        # The Windows registry sometimes maps .js to text/plain, which breaks ES modules.
        mimetypes.add_type("text/javascript", ".js")
        mimetypes.add_type("text/css", ".css")
        app.mount("/", FrontendFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
