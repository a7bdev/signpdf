#!/usr/bin/env python3
"""Tiny conversion service: office/text files -> PDF via LibreOffice headless.
Images and PDFs are handled client-side; this endpoint is the fallback for the rest.

Hardening notes:
- Per-request private temp dir (mode 0700) via tempfile.mkdtemp, always cleaned up.
- LibreOffice invoked as an argument list (no shell), with an isolated user
  profile per job. The process runs in its own session/group and, on timeout,
  the WHOLE group is killed so no orphan soffice.bin keeps running.
- Deterministic output path (job/input.pdf): the converted file can never be
  confused with the uploaded source (which is job/input.<ext>, ext != pdf).
- Upload size limited (Flask MAX_CONTENT_LENGTH + explicit check) and file
  extensions restricted to a known allowlist. Fails safe with clear errors.
- Concurrency capped so a burst of large uploads cannot exhaust memory.
- On startup, stale job dirs left by a hard crash are swept.
"""
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from flask import Flask, jsonify, request, Response
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

MAX_UPLOAD_BYTES = 64 * 1024 * 1024        # 64 MB
CONVERT_TIMEOUT_SECONDS = 150
MAX_CONCURRENT_CONVERSIONS = 2             # cap parallel LibreOffice instances
STALE_JOB_SECONDS = 3600                   # sweep leftover job dirs older than 1h
SOFFICE_BIN = shutil.which('soffice') or '/usr/bin/soffice'

# Formats LibreOffice converts server-side. Images/PDF are client-side only.
ALLOWED_EXTENSIONS = frozenset({
    'doc', 'docx', 'odt', 'ott', 'rtf', 'txt', 'md', 'csv', 'tsv',
    'xls', 'xlsx', 'ods', 'ots',
    'ppt', 'pptx', 'odp', 'otp',
    'html', 'htm', 'xml', 'epub',
})

# Base work dir, private to the service user.
WORK = os.environ.get('SIGNCONV_WORKDIR', '/tmp/signconv')
os.makedirs(WORK, mode=0o700, exist_ok=True)
try:
    os.chmod(WORK, 0o700)
except OSError:
    pass

# Limit how many conversions run at once (each spawns LibreOffice).
_convert_slots = threading.Semaphore(MAX_CONCURRENT_CONVERSIONS)


def _sweep_stale_jobs():
    """Remove job dirs left behind by an earlier crash/SIGKILL."""
    now = time.time()
    try:
        entries = os.listdir(WORK)
    except OSError:
        return
    for entry in entries:
        if not entry.startswith('job-'):
            continue
        path = os.path.join(WORK, entry)
        try:
            if now - os.path.getmtime(path) > STALE_JOB_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


_sweep_stale_jobs()

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = MAX_UPLOAD_BYTES


@app.errorhandler(RequestEntityTooLarge)
def too_large(_e):
    return jsonify(error='الملف أكبر من الحد المسموح (64 ميغابايت)'), 413


@app.get('/convert/health')
def health():
    return jsonify(ok=True)


def _extension_of(filename):
    _, _, ext = filename.rpartition('.')
    return ext.lower() if ext and '.' in filename else ''


def _run_soffice(cmd, cwd, timeout):
    """Run LibreOffice in its own process group; on timeout kill the whole group
    so soffice.bin (spawned by the soffice wrapper) can't survive as an orphan.
    Returns (returncode, stderr_text). Raises TimeoutExpired on timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,   # new process group => group-kill is possible
    )
    try:
        _out, err = proc.communicate(timeout=timeout)
        return proc.returncode, (err or b'').decode('utf-8', 'ignore')
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise


@app.post('/convert')
def convert():
    if 'file' not in request.files:
        return jsonify(error='لم يصل أي ملف'), 400
    f = request.files['file']

    name = secure_filename(f.filename or '') or ''
    if not name:
        return jsonify(error='اسم الملف غير صالح'), 400

    ext = _extension_of(name)
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify(error='نوع الملف غير مدعوم للتحويل'), 415

    # Reject a burst of conversions rather than exhausting RAM.
    if not _convert_slots.acquire(blocking=False):
        return jsonify(error='الخدمة مشغولة حالياً، حاول بعد قليل'), 503

    job = None
    try:
        # Private per-request work dir (mkdtemp => mode 0700, unpredictable name).
        try:
            job = tempfile.mkdtemp(prefix='job-', dir=WORK)
        except OSError:
            return jsonify(error='تعذّر تجهيز مساحة العمل المؤقتة'), 500

        src = os.path.join(job, 'input.' + ext)
        try:
            f.save(src)
        except (OSError, IOError):
            return jsonify(error='تعذّر حفظ الملف المرفوع'), 500

        size = os.path.getsize(src)
        if size == 0:
            return jsonify(error='الملف فارغ'), 400
        if size > MAX_UPLOAD_BYTES:
            return jsonify(error='الملف أكبر من الحد المسموح (64 ميغابايت)'), 413

        profile = 'file://' + os.path.join(job, 'lo')   # isolated LO profile per job
        cmd = [
            SOFFICE_BIN, '--headless', '--norestore', '--nolockcheck',
            '--nologo', '--nodefault',
            '-env:UserInstallation=' + profile,
            '--convert-to', 'pdf', '--outdir', job, src,
        ]
        try:
            returncode, stderr_text = _run_soffice(
                cmd, cwd=job, timeout=CONVERT_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return jsonify(error='انتهت مهلة التحويل (ملف كبير جداً؟)'), 504
        except (OSError, FileNotFoundError):
            return jsonify(error='خدمة التحويل غير متوفرة حالياً'), 503

        # Deterministic output name; 'pdf' is not an allowed input ext, so this
        # file can only exist if LibreOffice produced it (never the source echoed back).
        pdf_path = os.path.join(job, 'input.pdf')
        if returncode != 0 or not os.path.isfile(pdf_path):
            # Log details server-side; do NOT leak internal paths/versions to the client.
            app.logger.warning('conversion failed (rc=%s): %s', returncode, stderr_text[:500])
            return jsonify(error='تعذّر تحويل هذا النوع من الملفات'), 422

        try:
            with open(pdf_path, 'rb') as fh:
                data = fh.read()
        except OSError:
            return jsonify(error='تعذّر قراءة الملف الناتج'), 500

        out = os.path.splitext(name)[0] + '.pdf'
        # secure_filename output is ASCII-safe; strip quotes defensively anyway.
        out = out.replace('"', '').replace('\\', '') or 'output.pdf'
        return Response(data, mimetype='application/pdf',
                        headers={'Content-Disposition': 'inline; filename="%s"' % out,
                                 'X-Content-Type-Options': 'nosniff'})
    finally:
        _convert_slots.release()
        if job:
            shutil.rmtree(job, ignore_errors=True)


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=8000, threaded=True)
