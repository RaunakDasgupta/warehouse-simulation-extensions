import importlib.util
from pathlib import Path

import pytest


path = Path(__file__).parents[1] / "tools" / "gate0" / "baseline.py"
spec = importlib.util.spec_from_file_location("gate0_baseline", path)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)


def test_drift_reports_added_removed_modified_and_environment_changes():
    actual = {"files": {"same": "1", "scene": "3", "new": "4"}, "versions": {"kit": "2"}}
    expected = {"files": {"same": "1", "scene": "1", "gone": "4"}, "versions": {"kit": "1"}}
    assert baseline.drift(expected, actual) == ["files.gone: removed", "files.new: added",
                                               "files.scene: changed", "versions.kit: changed"]


def test_inventory_ignores_credentials_generated_files_and_other_maps(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    for name in ("app.py", ".env", "private.key", "state.db", "app.pyc"):
        (root / name).write_text(name)
    paths = baseline.source_files(root, {".py"})
    assert list(paths) == [root / "app.py"]
    with pytest.raises(FileNotFoundError):
        list(baseline.source_files(tmp_path / "absent", {".py"}))
