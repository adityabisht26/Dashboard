"""The web server of the dashboard backend: the built frontend as static files, the WebSocket, and the
downloads of the recon results, of the ABEx records and of the CAMERA page's recordings and photos. What goes
over the WebSocket is decided in hub.py.

The WebSocket is carried by `wsproto`. uvicorn would take the `websockets` package if it finds one, and the
one Ubuntu 22.04 offers (9.1) does not work with its own Python 3.10: no WebSocket opens at all.
"""
import asyncio
import os

import uvicorn
import wsproto      # noqa: F401 uvicorn is told to use it: fail here, with a clear name, if it is missing
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from rover_dashboard import recon_files
from rover_dashboard.hub import Hub     # noqa: F401 for those who build the application


class Fresh(StaticFiles):
    """Static files the browser asks about every time, so a new build of the frontend is seen at once."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers['Cache-Control'] = 'no-cache'
        return response


def application(hub, web_root):
    """The FastAPI application around a hub."""
    app = FastAPI(title='rover_dashboard', docs_url=None, redoc_url=None, openapi_url=None)
    loop = asyncio.get_event_loop

    @app.on_event('startup')
    async def start():
        asyncio.ensure_future(hub.keep_house())

    @app.websocket('/ws')
    async def socket(websocket: WebSocket):
        await hub.serve(websocket)

    @app.get('/api/recon/runs')
    async def runs():
        return JSONResponse({'current': hub.ros.photographs()[0],
                             'runs': await loop().run_in_executor(None, hub.runs)})

    def refused(sender, what, reason):
        hub.audit.record(sender, 'download', what, 'rejected', reason)
        return PlainTextResponse(reason + '\n', status_code=404)

    @app.get('/api/recon/objects.csv')
    async def table(request: Request, run: str = ''):
        sender = request.client.host if request.client else 'unknown'
        what = 'GET /api/recon/objects.csv run=%s' % run[:80]
        try:
            name = await loop().run_in_executor(None, hub.run_asked_for, run)
            data = await loop().run_in_executor(None, recon_files.table, hub.settings['recon.root'], name)
        except recon_files.ReconError as exc:
            return refused(sender, what, str(exc))
        hub.audit.record(sender, 'download', what, 'accepted')
        hub.budget.spend(len(data), hub.clock())
        return Response(data, media_type='text/csv', headers={
            'Content-Disposition': 'attachment; filename="%s_objects.csv"' % name})

    @app.get('/api/recon/export.zip')
    async def bundle(request: Request, run: str = ''):
        sender = request.client.host if request.client else 'unknown'
        what = 'GET /api/recon/export.zip run=%s' % run[:80]
        try:
            name = await loop().run_in_executor(None, hub.run_asked_for, run)
            source, size = await loop().run_in_executor(None, recon_files.archive, hub.settings['recon.root'], name)
        except recon_files.ReconError as exc:
            return refused(sender, what, str(exc))
        hub.audit.record(sender, 'download', what, 'accepted')
        return StreamingResponse(hub.paced(source), media_type='application/zip', headers={
            'Content-Disposition': 'attachment; filename="%s.zip"' % name, 'Content-Length': str(size)})

    @app.get('/api/abex/export.zip')
    async def abex_bundle(request: Request):
        sender = request.client.host if request.client else 'unknown'
        what = 'GET /api/abex/export.zip'
        try:
            source, size, name = await loop().run_in_executor(None, hub.ros.science_archive)
        except (LookupError, OSError) as exc:
            return refused(sender, what, str(exc))
        hub.audit.record(sender, 'download', what, 'accepted', expedition=name)
        return StreamingResponse(hub.paced(source), media_type='application/zip', headers={
            'Content-Disposition': 'attachment; filename="%s.zip"' % name, 'Content-Length': str(size)})

    @app.get('/api/abex/picture')
    async def abex_picture(request: Request, name: str = ''):
        sender = request.client.host if request.client else 'unknown'
        what = 'GET /api/abex/picture name=%s' % name[:80]
        try:
            source, size = await loop().run_in_executor(None, hub.ros.science_picture, name)
        except (LookupError, OSError) as exc:
            return refused(sender, what, str(exc))
        hub.audit.record(sender, 'download', what, 'accepted')
        return StreamingResponse(hub.paced(source), media_type='image/jpeg', headers={
            'Content-Length': str(size), 'Cache-Control': 'no-cache'})

    @app.get('/api/cameras/file')
    async def camera_file(request: Request, name: str = ''):
        sender = request.client.host if request.client else 'unknown'
        what = 'GET /api/cameras/file name=%s' % name[:80]
        try:
            source, size, kind = await loop().run_in_executor(None, hub.ros.camera_file, name)
        except (LookupError, OSError) as exc:
            return refused(sender, what, str(exc))
        hub.audit.record(sender, 'download', what, 'accepted')
        return StreamingResponse(hub.paced(source), media_type=kind, headers={
            'Content-Disposition': 'attachment; filename="%s"' % name, 'Content-Length': str(size),
            'Cache-Control': 'no-cache'})

    if os.path.isfile(os.path.join(web_root, 'index.html')):
        app.mount('/', Fresh(directory=web_root, html=True), name='frontend')
    else:
        @app.get('/')
        async def not_built():
            return PlainTextResponse('The backend runs, but the frontend is not built: no index.html in %s.\n'
                                     'See the README of rover_dashboard.\n' % web_root, status_code=503)
    return app


def web_server(app, host, port):
    """The uvicorn server for the application, not yet running."""
    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, ws='wsproto', log_level='warning',
                                         access_log=False))
