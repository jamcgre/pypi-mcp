import glob
import json
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from mcp.server import MCPServer
from packaging.requirements import Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet

mcp = MCPServer("pypi-mcp", version="1.0.0")


class PackageMissing(Exception):
    pass


def _string_field(table, key):
    if key not in table or table[key] is None:
        return ""
    value = table[key]
    if not isinstance(value, str):
        raise ValueError(f"invalid {key}")
    return value


def _parse_license(value):
    if value is None:
        return {"text": "", "file": ""}
    if isinstance(value, str):
        return {"text": value, "file": ""}
    if isinstance(value, dict):
        text = value.get("text", "")
        file = value.get("file", "")
        if not isinstance(text, str) or not isinstance(file, str):
            raise ValueError("invalid license format")
        return {"text": text, "file": file}
    raise ValueError("invalid license format")


def _split_requirement(text):
    requirement = Requirement(text)
    if requirement.url is not None:
        return requirement.name, requirement.url
    return requirement.name, str(requirement.specifier)


def _requirement_map(items):
    if not isinstance(items, list):
        raise ValueError("invalid dependencies")
    found = {}
    for item in items:
        if not isinstance(item, str):
            raise ValueError("invalid dependencies")
        name, value = _split_requirement(item)
        found[name] = value
    return found


def _group_map(table, skip_non_strings):
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise ValueError("invalid dependency table")
    groups = {}
    for name, items in table.items():
        if not isinstance(items, list):
            raise ValueError("invalid dependency table")
        if skip_non_strings:
            items = [item for item in items if isinstance(item, str)]
        groups[name] = _requirement_map(items)
    return groups


def _workspace_members(data):
    tool = data.get("tool", {})
    if tool is None:
        return []
    if not isinstance(tool, dict):
        raise ValueError("invalid tool table")
    if "uv" not in tool:
        return []
    uv = tool["uv"]
    if not isinstance(uv, dict):
        raise ValueError("invalid uv table")
    if "workspace" not in uv:
        return []
    workspace = uv["workspace"]
    if not isinstance(workspace, dict):
        raise ValueError("invalid workspace table")
    if "members" not in workspace or workspace["members"] is None:
        return []
    members = workspace["members"]
    if not isinstance(members, list) or any(not isinstance(item, str) for item in members):
        raise ValueError("invalid workspace members")
    return list(members)


@mcp.tool(
    description="Read a pyproject.toml and return the manifest",
    structured_output=False,
)
def package_manifest(path):
    """Read a pyproject.toml and return the manifest"""
    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    if not isinstance(data, dict):
        raise ValueError("invalid pyproject.toml")

    project = data.get("project", {})
    if project is None:
        project = {}
    if not isinstance(project, dict):
        raise ValueError("invalid project table")

    dependencies = project.get("dependencies", [])
    if dependencies is None:
        dependencies = []

    return {
        "name": _string_field(project, "name"),
        "version": _string_field(project, "version"),
        "description": _string_field(project, "description"),
        "license": _parse_license(project.get("license")),
        "dependencies": _requirement_map(dependencies),
        "optional-dependencies": _group_map(project.get("optional-dependencies"), False),
        "dependency-groups": _group_map(data.get("dependency-groups"), True),
        "members": _workspace_members(data),
    }


def _member_matches(directory, pattern):
    if "**" in pattern:
        return []
    parts = pattern.replace("\\", "/").split("/")
    if parts == [""]:
        return []
    matches = glob.glob(str(directory.joinpath(*parts)))
    matches.sort()
    return matches


@mcp.tool(
    description="Read a project's pyproject.toml and the pyproject.toml files that match its workspace member patterns",
    structured_output=False,
)
def project_manifest(directory):
    """Read a project's pyproject.toml and the pyproject.toml files that match its workspace member patterns"""
    root = Path(directory)
    root_file = root / "pyproject.toml"
    manifest = package_manifest(str(root_file))
    packages = [{"path": str(root_file), "manifest": manifest}]

    for pattern in manifest["members"]:
        for match in _member_matches(root, pattern):
            member_file = Path(match) / "pyproject.toml"
            if not member_file.is_file():
                continue
            packages.append({
                "path": str(member_file),
                "manifest": package_manifest(str(member_file)),
            })

    return {"packages": packages}


def _license_from_info(info):
    expression = info.get("license_expression")
    if isinstance(expression, str) and expression != "":
        return expression
    license_name = info.get("license")
    if isinstance(license_name, str):
        return license_name
    return ""


def _registry_url(name):
    return "https://pypi.org/pypi/" + urllib.parse.quote(name, safe="") + "/json"


def fetch_project(name):
    request = urllib.request.Request(_registry_url(name), method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = response.status
            body = response.read()
    except urllib.error.HTTPError as err:
        status = err.code
        body = b""
    if status == 404:
        raise PackageMissing("package not found")
    if status != 200:
        raise RuntimeError(f"registry returned {status}")
    try:
        document = json.loads(body)
    except json.JSONDecodeError as err:
        raise RuntimeError("registry returned invalid json") from err
    if not isinstance(document, dict):
        raise RuntimeError("registry returned invalid json")
    return document


@mcp.tool(
    description="Return version and license of a project from PyPI",
    structured_output=False,
)
def package_info(name):
    """Return version and license of a project from PyPI"""
    try:
        document = fetch_project(name)
    except PackageMissing as err:
        raise RuntimeError("registry returned 404") from err
    info = document.get("info")
    if not isinstance(info, dict):
        info = {}
    version = info.get("version")
    if not isinstance(version, str):
        version = ""
    return {"version": version, "license": _license_from_info(info)}


def lookup_latest(name):
    info = fetch_project(name).get("info")
    if not isinstance(info, dict):
        raise RuntimeError("registry returned no version")
    version = info.get("version")
    if not isinstance(version, str) or version == "":
        raise RuntimeError("registry returned no version")
    return version


def _freshness_row(path, name, source, rng):
    row = {
        "path": path,
        "name": name,
        "source": source,
        "range": rng,
        "latest": "",
        "status": "",
    }
    if rng == "":
        row["status"] = "inside"
        return row
    try:
        specifier = SpecifierSet(rng)
    except InvalidSpecifier:
        row["status"] = "unparsed"
        return row
    try:
        latest = lookup_latest(name)
    except PackageMissing:
        row["status"] = "missing"
        return row
    row["latest"] = latest
    row["status"] = "inside" if specifier.contains(latest) else "outside"
    return row


@mcp.tool(
    description="Report whether the latest PyPI version of each declared dependency falls outside that dependency's specifier",
    structured_output=False,
)
def dependency_freshness(directory):
    """Report whether the latest PyPI version of each declared dependency falls outside that dependency's specifier"""
    project = project_manifest(directory)
    rows = []
    for package in project["packages"]:
        path = package["path"]
        manifest = package["manifest"]
        for name, rng in manifest["dependencies"].items():
            rows.append(_freshness_row(path, name, "dependencies", rng))
        for group, deps in manifest["optional-dependencies"].items():
            source = f"optional-dependencies:{group}"
            for name, rng in deps.items():
                rows.append(_freshness_row(path, name, source, rng))
        for group, deps in manifest["dependency-groups"].items():
            source = f"dependency-groups:{group}"
            for name, rng in deps.items():
                rows.append(_freshness_row(path, name, source, rng))
    rows.sort(key=lambda row: (row["path"], row["source"], row["name"]))
    return {"rows": rows}


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
