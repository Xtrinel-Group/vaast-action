import os
import shutil
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import fake_release  # noqa: E402

COSIGN = os.environ.get("COSIGN") or shutil.which("cosign")


def _path_with_cosign() -> str:
    if not COSIGN:
        pytest.fail("cosign isn't installed (set COSIGN or put it on PATH)")
    bindir = Path(COSIGN).resolve().parent
    link = Path(os.environ.get("TMPDIR", "/tmp")) / "vaast-action-tests-bin"
    link.mkdir(exist_ok=True)
    target = link / "cosign"
    if not target.exists():
        target.symlink_to(Path(COSIGN).resolve())
    return f"{link}:{bindir}:/usr/bin:/bin:/usr/sbin:/sbin"


@pytest.fixture(scope="session")
def tool_path():
    return _path_with_cosign()


@pytest.fixture(scope="session", autouse=True)
def _cosign_on_path(tool_path):
    os.environ["PATH"] = tool_path + ":" + os.environ.get("PATH", "")


class Server:
    def __init__(self, root: Path):
        self.root = root
        self.requests: list[str] = []
        server = self

        class H(SimpleHTTPRequestHandler):
            def do_GET(self):
                server.requests.append(self.path)
                super().do_GET()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(H, directory=str(root)))
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()


@pytest.fixture()
def release(tmp_path):
    """A fresh signed release per test, so a test can tamper with it."""
    r = fake_release.build(tmp_path / "fake")
    srv = Server(r["base"])
    yield {**r, "server": srv}
    srv.httpd.shutdown()


def run(script: str, env: dict, cwd: Path | None = None, text: bool = True) -> subprocess.CompletedProcess:
    """Run one of the action's scripts with only the env a composite step would give it."""
    base = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"),
            "GITHUB_ACTION_PATH": str(ROOT)}
    return subprocess.run(["bash", str(ROOT / "scripts" / script)], env={**base, **env}, cwd=cwd,
                          capture_output=True, text=text)


def outputs(path: Path) -> dict:
    if not path.exists():
        return {}
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
