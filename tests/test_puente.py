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
