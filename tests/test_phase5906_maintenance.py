from __future__ import annotations

import errno
import json
import os
import stat
from pathlib import Path

import pytest

from app.auto_trading.maintenance import ATTEMPT_FILES, POSITION_FILES, MaintenanceGate, local_state


def test_gate_missing_blocks_and_explicit_enable_resume(tmp_path: Path) -> None:
    directory = tmp_path / "maintenance"
    gate = MaintenanceGate(directory)
    assert gate.status() == "UNAVAILABLE"
    assert not directory.exists()
    with pytest.raises(OSError):
        gate.resume()
    gate.enable()
    assert MaintenanceGate(directory).status() == "DRAIN"
    gate.resume()
    assert MaintenanceGate(directory).status() == "NORMAL"
    gate.enable()
    assert gate.status() == "DRAIN"


def test_mode_change_cannot_race_admitted_entry(tmp_path: Path) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    gate.resume()
    with gate.entry_permission() as mode:
        assert mode == "NORMAL"
        with pytest.raises(BlockingIOError):
            gate.enable()
        assert gate.status() == "BUSY"
    gate.enable()
    with gate.entry_permission() as mode:
        assert mode == "DRAIN"
        with pytest.raises(BlockingIOError):
            gate.resume()


def test_order_exception_propagates_and_releases_lock(tmp_path: Path) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    gate.resume()
    with pytest.raises(OSError, match="order failure"), gate.entry_permission() as mode:
        assert mode == "NORMAL"
        raise OSError("order failure")
    gate.enable()
    assert gate.status() == "DRAIN"


@pytest.mark.parametrize("damage", ["missing", "malformed", "public", "symlink", "hardlink"])
def test_invalid_mode_never_admits(tmp_path: Path, damage: str) -> None:
    directory = tmp_path / "maintenance"
    gate = MaintenanceGate(directory)
    gate.enable()
    mode = directory / "mode"
    if damage == "missing":
        mode.unlink()
    elif damage == "malformed":
        mode.write_text("UNKNOWN")
    elif damage == "public":
        mode.chmod(0o644)
    elif damage == "symlink":
        mode.unlink()
        mode.symlink_to(tmp_path / "elsewhere")
    else:
        link = getattr(os, "link", None)
        if link is None:
            pytest.skip("native hardlink creation unavailable; metadata rejection tested separately")
        try:
            link(mode, tmp_path / "alias")
        except NotImplementedError:
            pytest.skip("native hardlink creation unavailable; metadata rejection tested separately")
        except OSError as exc:
            if exc.errno not in {errno.ENOSYS, errno.EOPNOTSUPP}:
                raise
            pytest.skip("filesystem does not support hardlinks; metadata rejection tested separately")
    assert gate.status() == "UNAVAILABLE"


def test_status_requires_all_three_attempt_stores(tmp_path: Path) -> None:
    for name in POSITION_FILES:
        (tmp_path / name).write_text("[]")
    for name in ATTEMPT_FILES:
        (tmp_path / name).write_text(json.dumps({"halted": False, "order_attempt": None}))
    assert local_state(tmp_path)["local_state_clear"] is True
    path = tmp_path / ATTEMPT_FILES[1]
    path.unlink()
    assert local_state(tmp_path)["local_state_clear"] is False
    path.write_text(json.dumps({"halted": False, "order_attempt": {"status": "ACKED"}}))
    assert local_state(tmp_path)["local_state_clear"] is False


@pytest.mark.parametrize("row", [None, {"status": "UNKNOWN"}, {"status": "OPEN"}, {"status": "CLOSED"}])
def test_status_rejects_invalid_or_unresolved_positions(tmp_path: Path, row: object) -> None:
    for name in POSITION_FILES:
        (tmp_path / name).write_text("[]")
    for name in ATTEMPT_FILES:
        (tmp_path / name).write_text(json.dumps({"halted": False, "order_attempt": None}))
    (tmp_path / POSITION_FILES[0]).write_text(json.dumps([row]))
    assert local_state(tmp_path)["local_state_clear"] is False


@pytest.mark.parametrize("name", ["mode", "entry.lock"])
@pytest.mark.parametrize("link_count", [0, 2])
def test_unsafe_link_metadata_rejected_without_os_link(
    tmp_path: Path, name: str, link_count: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = MaintenanceGate(tmp_path / "maintenance")
    gate.enable()
    gate.resume()
    assert gate.status() == "NORMAL"
    target = (gate.directory / name).stat()
    original_fstat = os.fstat

    def simulated_fstat(fd: int) -> os.stat_result:
        meta = original_fstat(fd)
        if stat.S_ISREG(meta.st_mode) and (meta.st_dev, meta.st_ino) == (target.st_dev, target.st_ino):
            fields = list(meta)
            fields[stat.ST_NLINK] = link_count
            return os.stat_result(fields)
        return meta

    with monkeypatch.context() as patch:
        patch.setattr(os, "fstat", simulated_fstat)
        with gate.entry_permission() as mode:
            assert mode == "UNAVAILABLE"
        with pytest.raises(ValueError, match="unsafe maintenance file"):
            gate.resume()
    assert gate.status() == "NORMAL"
