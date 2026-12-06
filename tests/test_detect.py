from __future__ import annotations

import os
from pathlib import Path

from vio_installer import detect


def _with_apt(monkeypatch):
    monkeypatch.setattr(
        detect.shutil,
        "which",
        lambda name: "/usr/bin/apt-get" if name == "apt-get" else None,
    )


def _os_release(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "os-release"
    path.write_text(text, encoding="utf-8")
    return path


def test_parse_os_release_quotes_and_comments():
    data = detect.parse_os_release_text(
        '# comment\nNAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\nEMPTY=\n'
    )
    assert data["NAME"] == "Ubuntu"
    assert data["ID"] == "ubuntu"
    assert data["VERSION_ID"] == "24.04"
    assert data["EMPTY"] == ""


def test_ubuntu_2404_is_supported(tmp_path, monkeypatch):
    _with_apt(monkeypatch)
    info = detect.detect_os(
        _os_release(
            tmp_path,
            'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04 LTS"\n',
        )
    )
    assert info.family == "ubuntu"
    assert info.supported is True
    assert info.apt_available is True
    assert info.version_id == "24.04"


def test_ubuntu_2504_warns_about_python_313(tmp_path, monkeypatch):
    _with_apt(monkeypatch)
    info = detect.detect_os(
        _os_release(tmp_path, 'ID=ubuntu\nVERSION_ID="25.04"\nPRETTY_NAME="Ubuntu 25.04"\n')
    )
    assert any("3.13" in warning for warning in info.warnings)


def test_ubuntu_2204_is_supported_with_old_version_warning(tmp_path, monkeypatch):
    _with_apt(monkeypatch)
    info = detect.detect_os(_os_release(tmp_path, 'ID=ubuntu\nVERSION_ID="22.04"\n'))
    assert info.supported is True
    assert any("older" in warning for warning in info.warnings)


def test_mint_derivative_is_ubuntu_like(tmp_path, monkeypatch):
    _with_apt(monkeypatch)
    info = detect.detect_os(
        _os_release(
            tmp_path,
            'ID=linuxmint\nID_LIKE="ubuntu debian"\nVERSION_ID="22"\nPRETTY_NAME="Linux Mint 22"\n',
        )
    )
    assert info.family == "ubuntu-like"
    assert info.supported is True
    assert any("not Ubuntu itself" in warning for warning in info.warnings)


def test_fedora_is_not_supported_even_with_apt(tmp_path, monkeypatch):
    _with_apt(monkeypatch)
    info = detect.detect_os(_os_release(tmp_path, 'ID=fedora\nVERSION_ID="41"\n'))
    assert info.family == "other"
    assert info.supported is False


def test_missing_os_release_raises(tmp_path):
    try:
        detect.detect_os(tmp_path / "missing")
    except detect.DetectionError as exc:
        assert "not found" in str(exc)
    else:
        raise AssertionError("DetectionError expected")


def test_parse_version():
    assert detect.parse_version("24.04") == (24, 4)
    assert detect.parse_version("24.04.1 LTS") == (24, 4, 1)
    assert detect.parse_version("") == ()
    assert detect.parse_version("noble") == ()


def test_detect_python_current_interpreter():
    import sys

    info = detect.detect_python(sys.executable)
    assert info.path.is_file()
    assert info.version[:2] == sys.version_info[:2]
    assert info.supported is True


def test_disk_free_gb(tmp_path):
    assert detect.disk_free_gb(tmp_path) > 0


def test_apt_lists_age(tmp_path):
    lists = tmp_path / "lists"
    lists.mkdir()
    assert detect.apt_lists_age_hours(lists) > 1000
    (lists / "Packages").write_text("x", encoding="utf-8")
    os.utime(lists / "Packages", (1, 1))
    assert detect.apt_lists_age_hours(lists) > 24
