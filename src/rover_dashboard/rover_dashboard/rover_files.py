"""The rover's file port: the downloads of the dashboard, as plain HTTP on link.port + 1 (5501).

    GET /api/cameras/file?name=<file>       a recording or photo of the CAMERA page
    GET /api/abex/export.zip                the ABEx records of the expedition
    GET /api/abex/picture?name=<file>       a photo or panorama of the ABEx records
    GET /api/recon/runs                     the recon runs on the rover's disk (JSON)
    GET /api/recon/objects.csv?run=<run>    the object list of a run
    GET /api/recon/export.zip?run=<run>     a run's files as a ZIP

The base station fetches from here when a browser asks for a download (base_server.py). It is a port of its own
so that a large file never holds up the telemetry. To try it on the rover:

    curl -s http://127.0.0.1:5501/api/recon/runs

Each of these only reads. Every download is written to the audit trail. No ROS imports.
"""
import http.server
import json
import os
import shutil
import threading
import urllib.parse

from rover_dashboard import recon_files


def recon_runs(root):
    """The runs in the recon folder, newest first."""
    root = os.path.expanduser(root)
    found = []
    if os.path.isdir(root):
        for name in os.listdir(root):
            try:
                found.append({'run': name, 'written': os.path.getmtime(os.path.join(root, name, 'objects.json'))})
            except OSError:
                continue
    found.sort(key=lambda entry: -entry['written'])
    return found


def serve(node, host, port):
    """Start the file port in a thread of its own. `node` is the RoverNode. Returns the server (shutdown() ends
    it)."""
    cfg = node.cfg

    def current_run():
        entry = node.newest.get('object_map')
        return entry[0].run_id if entry is not None else ''

    def run_asked_for(run):
        """The run a download is about: the one named, else the one the object map is on, else the newest."""
        if run:
            return run
        found = recon_runs(cfg['recon.root'])
        return current_run() or (found[0]['run'] if found else '')

    def open_download(path, query):
        """(open file or bytes, size, media type, file name or '') of a download. LookupError or
        recon_files.ReconError when there is no such thing."""
        name = query.get('name', [''])[0]
        run = query.get('run', [''])[0]
        if path == '/api/cameras/file':
            source, size, kind = node.recorder.open_file(name)
            return source, size, kind, name
        if path == '/api/abex/export.zip':
            source, size, expedition = node.science.archive()
            return source, size, 'application/zip', expedition + '.zip'
        if path == '/api/abex/picture':
            source, size = node.science.open_picture(name)
            return source, size, 'image/jpeg', ''
        if path == '/api/recon/runs':
            data = json.dumps({'current': current_run(), 'runs': recon_runs(cfg['recon.root'])}).encode()
            return data, len(data), 'application/json', ''
        if path == '/api/recon/objects.csv':
            run = run_asked_for(run)
            data = recon_files.table(cfg['recon.root'], run)
            return data, len(data), 'text/csv', run + '_objects.csv'
        if path == '/api/recon/export.zip':
            run = run_asked_for(run)
            source, size = recon_files.archive(cfg['recon.root'], run)
            return source, size, 'application/zip', run + '.zip'
        raise LookupError('there is no %s' % path)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                   # noqa: N802 the name http.server asks for
            url = urllib.parse.urlsplit(self.path)
            what = 'GET %s' % self.path[:200]
            try:
                source, size, kind, name = open_download(url.path, urllib.parse.parse_qs(url.query))
            except (LookupError, OSError, recon_files.ReconError) as exc:
                node.audit.record(self.client_address[0], 'download', what, 'rejected', str(exc))
                reason = (str(exc) + '\n').encode()
                self.send_response(404)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.send_header('Content-Length', str(len(reason)))
                self.end_headers()
                self.wfile.write(reason)
                return
            node.audit.record(self.client_address[0], 'download', what, 'accepted')
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(size))
            self.send_header('Cache-Control', 'no-cache')
            if name:
                self.send_header('Content-Disposition', 'attachment; filename="%s"' % name)
            self.end_headers()
            try:
                if isinstance(source, bytes):
                    self.wfile.write(source)
                else:
                    shutil.copyfileobj(source, self.wfile, 1 << 16)
            except OSError:
                pass                        # the base station went away in the middle
            finally:
                if not isinstance(source, bytes):
                    source.close()

        def log_message(self, *arguments):  # the audit trail has the downloads; the terminal stays quiet
            pass

    server = http.server.ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name='files', daemon=True).start()
    return server
