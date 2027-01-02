import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "write_latest_json",
    Path(__file__).resolve().parents[1] / "scripts" / "write_latest_json.py",
)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
build_manifest = _MODULE.build_manifest


def test_latest_json_maps_signed_desktop_artifacts(tmp_path: Path) -> None:
    artifacts = {
        "Research Loop_0.11.0_amd64.AppImage": "linux-signature",
        "Research Loop_0.11.0_x64-setup.exe": "windows-signature",
        "Research Loop_0.11.0_aarch64.app.tar.gz": "mac-arm-signature",
        "Research Loop_0.11.0_x64.app.tar.gz": "mac-intel-signature",
    }
    for name, signature in artifacts.items():
        (tmp_path / name).write_bytes(b"bundle")
        (tmp_path / f"{name}.sig").write_text(signature + "\n", encoding="utf-8")

    manifest = build_manifest(
        tmp_path,
        version="v0.11.0",
        repo="ahmadshah2103/research-loop",
        tag="v0.11.0",
        notes="Ship the updater.",
        pub_date="2027-01-02T00:00:00Z",
    )

    assert manifest["version"] == "0.11.0"
    platforms = manifest["platforms"]
    assert isinstance(platforms, dict)
    assert platforms["linux-x86_64"]["signature"] == "linux-signature"
    assert platforms["windows-x86_64"]["url"].endswith("Research%20Loop_0.11.0_x64-setup.exe")
    assert platforms["darwin-aarch64"]["signature"] == "mac-arm-signature"
    assert platforms["darwin-x86_64"]["signature"] == "mac-intel-signature"


def test_latest_json_requires_signatures(tmp_path: Path) -> None:
    (tmp_path / "Research Loop_0.11.0_amd64.AppImage").write_bytes(b"bundle")
    try:
        build_manifest(
            tmp_path,
            version="0.11.0",
            repo="ahmadshah2103/research-loop",
            tag="v0.11.0",
        )
    except SystemExit as exc:
        assert "Missing updater signature" in str(exc)
    else:
        raise AssertionError("expected missing signature to fail")
