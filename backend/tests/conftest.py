"""Install isolated settings before pytest imports any application modules."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

runtime = BACKEND / "tests" / ".pytest_runtime"
runtime.mkdir(exist_ok=True)
_session = TemporaryDirectory(dir=runtime, ignore_cleanup_errors=True)
root = Path(_session.name)
database_url = f"sqlite+aiosqlite:///{(root / 'test.db').as_posix()}"
os.environ.update(
    # SFS subprocesses invoke python3 by name. Use the pytest interpreter directory.
    PATH=os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", ""))),
    DATABASE_URL=database_url,
    STORAGE_WORK_DIR=str(root / "work"),
    STORAGE_NAS_DIR=str(root / "nas"),
    CC_HOME_ROOT=str(root / "cc_home"),
    AUTH_LDAP_ENABLED="false",
    LDAP_MODE="mock",
    REQUIRE_BYOK="true",
    RUN_TIMEOUT_SECONDS="60",
)

from app.config import settings  # noqa: E402

assert settings.database_url == database_url
assert Path(settings.storage_work_dir) == root / "work"
assert Path(settings.storage_nas_dir) == root / "nas"
assert Path(settings.cc_home_root) == root / "cc_home"
