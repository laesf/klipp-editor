import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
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


def test_server_binds_a_free_port_and_tells_the_host_which():
    env = {key: value for key, value in os.environ.items() if key != "KLIPP_PORT"}
    env.update({"KLIPP_API_TOKEN": "token", "KLIPP_EXIT_ON_STDIN_EOF": "1"})
    process = subprocess.Popen(
        [sys.executable, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True
    )
    try:
        line = process.stdout.readline().strip()
        assert line.startswith("KLIPP_PORT="), line
        request = urllib.request.Request(f"http://127.0.0.1:{line.removeprefix('KLIPP_PORT=')}/health", headers={"Authorization": "Bearer token"})
        # The port is printed once bound, so the server may still be starting.
        for _ in range(100):
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    assert json.load(response) == {"status": "ok"}
                    break
            except urllib.error.URLError:
                time.sleep(0.1)
        else:
            raise AssertionError("the server did not answer on the port it printed")
    finally:
        process.stdin.close()
        process.wait(timeout=60)
