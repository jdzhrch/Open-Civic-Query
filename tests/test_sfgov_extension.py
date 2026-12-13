from __future__ import annotations

import importlib.util
import json
import re
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

from opencivicquery.config import load_deployment

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extensions" / "sfgov-desktop"


def builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "build_sfgov_extension", ROOT / "scripts" / "build_sfgov_extension.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry_module() -> ModuleType:
    """The extension's entry file, loaded without starting the server."""
    spec = importlib.util.spec_from_file_location("sfgov_entry", EXTENSION / "server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sfgov_tool_names() -> set[str]:
    source = (ROOT / "src" / "opencivicquery" / "mcp_server.py").read_text()
    return set(re.findall(r'@tool\(\s*name="([a-z_]+_sfgov(?:_[a-z_]+)?)"', source))


def test_the_manifest_runs_the_entry_file_with_uv_and_lists_the_sfgov_tools() -> None:
    manifest = json.loads((EXTENSION / "manifest.json").read_text())

    assert manifest["manifest_version"] == "0.4"
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", manifest["version"])
    server = manifest["server"]
    assert server["type"] == "uv" and server["entry_point"] == "server.py"
    assert server["mcp_config"]["command"] == "uv"
    assert server["mcp_config"]["args"] == [
        "run",
        "--frozen",
        "--no-dev",
        "--directory",
        "${__dirname}",
        "server.py",
    ]
    names = {tool["name"] for tool in manifest["tools"]}
    muckrock = {"search_muckrock_requests", "get_muckrock_request"}
    legiscan = {"search_congress_bills", "get_congress_bill", "get_bill_text"}
    assert names == sfgov_tool_names() | muckrock | legiscan | {"pin_snapshot", "get_snapshot"}
    assert server["mcp_config"]["env"] == {
        "OPENCIVICQUERY_MUCKROCK_USERNAME": "${user_config.muckrock_username}",
        "OPENCIVICQUERY_MUCKROCK_PASSWORD": "${user_config.muckrock_password}",
        "OPENCIVICQUERY_LEGISCAN_API_KEY": "${user_config.legiscan_api_key}",
    }
    assert manifest["user_config"]["muckrock_password"]["sensitive"] is True
    assert manifest["user_config"]["muckrock_username"]["required"] is False
    assert manifest["user_config"]["legiscan_api_key"]["sensitive"] is True
    assert manifest["user_config"]["legiscan_api_key"]["required"] is False
    assert names == builder().EXPECTED_TOOLS
    assert legiscan == builder().LEGISCAN_TOOLS
    entry = entry_module()
    assert set(entry.offered_tools({}).split(",")) == names - legiscan
    assert set(entry.TOOLS.split(",")) == builder().BASE_TOOLS


@pytest.mark.parametrize(
    ("value", "offered"),
    [
        (None, False),
        ("", False),
        ("   ", False),
        ("${user_config.legiscan_api_key}", False),
        ("oops", False),
        ("Abc123-Abc123-Abc123", False),
        ("Abc123Abc123Abc123", True),
        (" Abc123Abc123Abc123 ", True),
    ],
)
def test_the_legiscan_tools_are_offered_only_with_a_key(value: str | None, offered: bool) -> None:
    entry = entry_module()
    environ = {} if value is None else {"OPENCIVICQUERY_LEGISCAN_API_KEY": value}
    tools = set(entry.offered_tools(environ).split(","))
    legiscan = {"search_congress_bills", "get_congress_bill", "get_bill_text"}
    assert (legiscan <= tools) is offered
    assert tools - legiscan == builder().BASE_TOOLS


def test_the_extension_deployment_loads() -> None:
    bundle = load_deployment(EXTENSION / "deployment.yaml")

    assert bundle.config.deployment_id == "sfgov-desktop"
    assert bundle.packs == []


def test_the_bundle_holds_the_server_and_nothing_built_or_tested() -> None:
    files = builder().bundle_files()

    for name in (
        "manifest.json",
        "server.py",
        "deployment.yaml",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "LICENSE",
        "src/opencivicquery/__init__.py",
        "src/opencivicquery/mcp_server.py",
        "src/opencivicquery/sources/sfgov.py",
        "src/opencivicquery/sources/sfgov_copy.py",
    ):
        assert name in files, name
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in files)
    assert not any(name.startswith(("tests/", "operations/", "dist/")) for name in files)
    assert "AGENTS.md" not in files and "MEMORY_INBOX.md" not in files


def test_the_build_writes_the_same_bytes_every_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = builder()
    monkeypatch.setattr(module, "DIST", tmp_path)

    first = module.build().read_bytes()
    output = module.build()

    assert output.read_bytes() == first
    assert output.name == "opencivicquery-sfgov.mcpb"
    with zipfile.ZipFile(output) as bundle:
        names = bundle.namelist()
        assert "manifest.json" in names and "server.py" in names
        assert json.loads(bundle.read("manifest.json")) == module.manifest()
