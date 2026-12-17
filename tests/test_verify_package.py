import importlib.util
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "devtools" / "verify_package.py"
_SPEC = importlib.util.spec_from_file_location("verify_package", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_VERIFY_PKG: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_VERIFY_PKG)


def test_verify_sdist_accepts_clean_and_rejects_leaked_tooling(tmp_path: Path):
    src_file = tmp_path / "init.py"
    src_file.write_text("# ok\n")

    clean_tar = tmp_path / "strif-3.2.0.tar.gz"
    with tarfile.open(clean_tar, "w:gz") as tf:
        tf.add(src_file, arcname="strif-3.2.0/src/strif/__init__.py")
    _VERIFY_PKG.verify_sdist(clean_tar)

    leaked_tar = tmp_path / "strif-3.2.0-leaked.tar.gz"
    with tarfile.open(leaked_tar, "w:gz") as tf:
        tf.add(src_file, arcname="strif-3.2.0/src/strif/__init__.py")
        tf.add(src_file, arcname="strif-3.2.0/.tbd/config.yml")
    with pytest.raises(ValueError, match=r"\.tbd"):
        _VERIFY_PKG.verify_sdist(leaked_tar)

    leaked_test_tar = tmp_path / "strif-3.2.0-repo-test.tar.gz"
    with tarfile.open(leaked_test_tar, "w:gz") as tf:
        tf.add(src_file, arcname="strif-3.2.0/src/strif/__init__.py")
        tf.add(src_file, arcname="strif-3.2.0/tests/test_verify_package.py")
    with pytest.raises(ValueError, match=r"test_verify_package\.py"):
        _VERIFY_PKG.verify_sdist(leaked_test_tar)

    # verify_sdist_pytest unpacks the tarball cleanly and runs pytest with no checkout access.
    runnable_tar = tmp_path / "strif-3.2.0-runnable.tar.gz"
    ok_test = tmp_path / "test_smoke.py"
    ok_test.write_text("import sample_pkg\ndef test_ok(): assert sample_pkg.VAL == 1\n")
    pkg_init = tmp_path / "sample_init.py"
    pkg_init.write_text("VAL = 1\n")
    with tarfile.open(runnable_tar, "w:gz") as tf:
        tf.add(pkg_init, arcname="strif-3.2.0/src/sample_pkg/__init__.py")
        tf.add(ok_test, arcname="strif-3.2.0/tests/test_smoke.py")
    _VERIFY_PKG.verify_sdist_pytest(runnable_tar)


def test_verify_wheel_checks_contents_and_pep440_tag_match(tmp_path: Path):
    whl = tmp_path / "strif-3.2.0rc1-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w") as zf:
        zf.writestr("strif/__init__.py", "")
        zf.writestr("strif/py.typed", "")
        zf.writestr("strif-3.2.0rc1.dist-info/METADATA", "Name: strif\nVersion: 3.2.0rc1\n")

    assert _VERIFY_PKG.verify_wheel(whl, expect_tag="v3.2.0-rc.1") == "3.2.0rc1"
    with pytest.raises(ValueError, match="expects version"):
        _VERIFY_PKG.verify_wheel(whl, expect_tag="v3.2.0")

    missing_typed = tmp_path / "strif-3.2.0-notyped.whl"
    with zipfile.ZipFile(missing_typed, "w") as zf:
        zf.writestr("strif/__init__.py", "")
        zf.writestr("strif-3.2.0.dist-info/METADATA", "Name: strif\nVersion: 3.2.0\n")
    with pytest.raises(ValueError, match=r"py\.typed"):
        _VERIFY_PKG.verify_wheel(missing_typed)


def test_resolved_uv_env_absolutizes_relative_config():
    resolved = _VERIFY_PKG._resolved_uv_env({"UV_CONFIG_FILE": "uv.toml"})
    assert Path(resolved["UV_CONFIG_FILE"]).is_absolute()
    assert Path(resolved["UV_CONFIG_FILE"]).name == "uv.toml"
