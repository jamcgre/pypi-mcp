# pypi-mcp

MCP server that reads `pyproject.toml` files and checks declared dependency specifiers against the latest version on PyPI.

The server speaks MCP over stdin and stdout. It has four tools.

## Tools

### `package_manifest`

Reads one `pyproject.toml`. Argument: `path`, the file path.

Returns `name`, `version`, `description`, `license`, `dependencies`, `optional-dependencies`, `dependency-groups`, and `members`. A missing string is `""`. A missing map is `{}` and a missing `members` list is `[]`. `license` is `{text, file}`: an SPDX string fills `text`, and a `{text}` or `{file}` table fills the matching field. Any other license shape fails this call. Dependency values are the specifier only (`>=2.28`, `==1.2.3`, or `""` when the name is bare). Extras and environment markers are not part of that specifier. A repeated name keeps the last specifier. A direct reference keeps its URL. Non-string dependency-group items, such as `{include-group = "test"}`, are skipped. `members` is `[tool.uv.workspace].members`.

### `package_info`

Looks up one published project. Argument: `name`.

Sends `GET https://pypi.org/pypi/<name>/json` and returns `version` and `license` as strings. License is `info.license_expression` when that is a non-empty string, otherwise `info.license` when that is a string, otherwise `""`. A non-200 response fails this call.

### `project_manifest`

Reads a project. Argument: `directory`.

Reads `<directory>/pyproject.toml`, then expands each `[tool.uv.workspace].members` pattern with a glob. The root file is first. Each entry's `path` is the `pyproject.toml` file. A match with no `pyproject.toml` is skipped. `*` matches one path segment, so a literal name such as `packages/client` works. Patterns that contain `**` are left unexpanded. Child `members` lists are not followed. `exclude` is not applied.

### `dependency_freshness`

Checks every declared dependency in a project. Argument: `directory`.

Calls `project_manifest`, then walks `dependencies`, `optional-dependencies`, and `dependency-groups`. Each row has `path`, `name`, `source`, `range`, `latest`, and `status`. `source` is `dependencies`, `optional-dependencies:<group>`, or `dependency-groups:<group>`. Rows are sorted by path, then source, then name.

`status` is one of:

| Status | Meaning |
| --- | --- |
| `inside` | The latest PyPI version satisfies the specifier. |
| `outside` | The latest PyPI version does not satisfy the specifier. |
| `unparsed` | The requirement is a direct reference. `latest` is empty and PyPI is not called. |
| `missing` | PyPI returned 404. `latest` is empty. |

A bare name is `inside` and does not call PyPI. Comparison uses `packaging.specifiers.SpecifierSet.contains`. A prerelease latest version is `outside` a specifier that does not request a prerelease. A registry failure other than 404 fails the whole call.

`requests>=2.28` against `2.32.3` is `inside`. `requests==2.0.0` against `2.32.3` is `outside`.

This server reads `pyproject.toml` only.

## Run

Install Python 3.11 or newer, then from this directory:

```sh
python -m venv .venv
.venv/bin/pip install -e .
```

Point an MCP client at the `pypi-mcp` command. In Cursor, a project `.cursor/mcp.json` looks like this:

```json
{
  "mcpServers": {
    "pypi-mcp": {
      "command": "/absolute/path/to/pypi-mcp"
    }
  }
}
```

On Windows the environment's Python is `.venv\Scripts\python.exe` and the command is `.venv\Scripts\pypi-mcp.exe`. Use an absolute path. Restart the MCP client after reinstalling so it picks up the new command.

```sh
python -m unittest
```
