"""El puente de Flutter (lnc/puente): protocolo, órdenes y el proceso real."""
import io
import json
import subprocess
import sys
import threading
from pathlib import Path

TMP = None
ROOT = Path(__file__).resolve().parent.parent


def test_channel_sends_one_utf8_line_per_message_from_many_threads():
    from lnc.puente.channel import Channel

    out = io.BytesIO()
    channel = Channel(io.BytesIO(b'{"a": 1}\n\n  \n{"b": "canci\xc3\xb3n"}\n'), out)
    assert list(channel.requests()) == [b'{"a": 1}\n', b'{"b": "canci\xc3\xb3n"}\n']
    threads = [threading.Thread(target=channel.send, args=({"id": k, "texto": "ñandú " * 500},)) for k in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = out.getvalue().split(b"\n")
    assert lines[-1] == b"" and len(lines) == 21
    assert sorted(json.loads(line)["id"] for line in lines[:-1]) == list(range(20))
    assert "ñandú".encode() in lines[0]


def test_channel_keeps_stdout_for_the_protocol():
    """print del motor y escrituras de C en el descriptor 1 van a stderr; el protocolo sale limpio."""
    code = ("import os; from lnc.puente.channel import open_std; channel = open_std(); print('ruido');"
            "os.write(1, b'ruido de C\\n'); channel.send({'id': 1, 'texto': 'canción'})")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout == '{"id": 1, "texto": "canción"}\n'.encode(), result.stdout
    assert b"ruido" in result.stderr and b"ruido de C" in result.stderr


def test_job_runs_in_a_worker_process_with_progress():
    from lnc.puente.jobs import Job
    from lnc.sesion.conversion import _analyze
    from tests.helpers import make_novel

    seen = []
    book = Job(_analyze, (str(make_novel()),), progress=lambda done, total: seen.append((done, total))).run()[0]
    assert book.blocks and seen and seen[-1][0] <= seen[-1][1]


def test_job_reports_book_errors_in_spanish():
    from lnc.puente.jobs import Job, WorkError
    from lnc.sesion.conversion import _analyze

    broken = TMP / "roto.pdf"
    broken.write_bytes(b"esto no es un PDF")
    try:
        Job(_analyze, (str(broken),)).run()
    except WorkError as e:
        assert str(e) and "Traceback" not in str(e)
    else:
        raise AssertionError("Un PDF roto no da error")


def test_job_cancel_kills_the_worker():
    import time

    from lnc.puente.jobs import Cancelled, Job

    job = Job(time.sleep, (60,))
    threading.Timer(2.0, job.cancel).start()
    started = time.perf_counter()
    try:
        job.run()
    except Cancelled:
        pass
    else:
        raise AssertionError("El trabajo cancelado terminó")
    assert time.perf_counter() - started < 20
    job.proc.join(10)
    assert not job.proc.is_alive()


def test_job_cancelled_before_starting_leaves_no_worker():
    import time

    from lnc.puente.jobs import Cancelled, Job

    job = Job(time.sleep, (60,))
    job.cancel()
    try:
        job.run()
    except Cancelled:
        pass
    else:
        raise AssertionError("El trabajo cancelado terminó")
    job.proc.join(10)
    assert not job.proc.is_alive()
