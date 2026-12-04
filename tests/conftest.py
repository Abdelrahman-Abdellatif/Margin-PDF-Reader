import os
import sys
import tempfile

# keep tests away from the real user data and from a running Margin window
_tmp = tempfile.mkdtemp(prefix="margin-tests-")
os.environ["XDG_DATA_HOME"] = os.path.join(_tmp, "data")
os.environ["XDG_RUNTIME_DIR"] = os.path.join(_tmp, "run")
os.makedirs(os.environ["XDG_RUNTIME_DIR"], exist_ok=True)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

import demo_pdf  # noqa: E402


@pytest.fixture
def demo(tmp_path):
    return demo_pdf.build(str(tmp_path / "demo.pdf"))
