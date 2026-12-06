"""Real-browser tests: every key screen in Chromium (Chrome / Edge), Firefox and WebKit (Safari), at phone, tablet
and laptop sizes. Run with: RUN_BROWSER_TESTS=1 BROWSERS=chromium,firefox,webkit pytest tests/browser
(needs: pip install playwright && python -m playwright install --with-deps chromium firefox webkit)."""
import os
import socket
import threading

import pytest

if os.environ.get("RUN_BROWSER_TESTS") != "1":
    collect_ignore_glob = ["test_*.py"]


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    from werkzeug.serving import make_server

    data = tmp_path_factory.mktemp("data")
    os.environ["HWTRACK_DATA_DIR"] = str(data)
    from app import create_app
    from app.db import commit
    from app.seed import seed

    app = create_app({"DATABASE": str(data / "hw.db"), "SECRET_KEY": "browser-tests", "ADMIN_USER": "admin",
                      "ADMIN_PASSWORD": "admin"})
    with app.app_context():
        seed()
        commit()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{port}", "app": app}
    srv.shutdown()


def pytest_generate_tests(metafunc):
    if "browser_name" in metafunc.fixturenames:
        names = [b.strip() for b in os.environ.get("BROWSERS", "chromium").split(",") if b.strip()]
        metafunc.parametrize("browser_name", names)
    if "size" in metafunc.fixturenames:
        metafunc.parametrize("size", [(390, 844), (820, 1180), (1366, 800)], ids=["phone", "tablet", "laptop"])
