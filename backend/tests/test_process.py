import os
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "server.py"


def test_server_exits_when_the_host_closes_stdin():
    env = {**os.environ, "KLIPP_PORT": "0", "KLIPP_API_TOKEN": "token", "KLIPP_EXIT_ON_STDIN_EOF": "1"}
    process = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    try:
        process.stdin.close()
        assert process.wait(timeout=60) == 0
    finally:
        process.kill()
