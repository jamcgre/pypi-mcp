import tempfile
import unittest
from pathlib import Path

import pypi_mcp


class PypiMcpTests(unittest.TestCase):
    def tempdir(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")

    def use_lookup(self, fn):
        original = pypi_mcp.lookup_latest
        pypi_mcp.lookup_latest = fn
        self.addCleanup(setattr, pypi_mcp, "lookup_latest", original)

    def test_string_license(self):
        got = self.manifest("""
[project]
name = "left-pad"
version = "1.0.0"
description = "pad a string"
license = "MIT OR Apache-2.0"
dependencies = [
  "requests>=2.28",
  "requests==2.32.3",
  "idna",
  "charset-normalizer[extra]>=3.0; python_version >= '3.10'",
  "local @ https://example.com/local.whl",
]

[project.optional-dependencies]
dev = ["pytest>=7", "pytest==8.0.0"]

[dependency-groups]
test = [
  "pytest>=7",
  {include-group = "dev"},
]

[tool.uv.workspace]
members = ["packages/*"]
""")

        self.assertEqual(got["name"], "left-pad")
        self.assertEqual(got["version"], "1.0.0")
        self.assertEqual(got["description"], "pad a string")
        self.assertEqual(got["license"], {"text": "MIT OR Apache-2.0", "file": ""})
        self.assertEqual(got["dependencies"]["requests"], "==2.32.3")
        self.assertEqual(got["dependencies"]["idna"], "")
        self.assertEqual(got["dependencies"]["charset-normalizer"], ">=3.0")
        self.assertEqual(got["dependencies"]["local"], "https://example.com/local.whl")
        self.assertEqual(got["optional-dependencies"]["dev"]["pytest"], "==8.0.0")
        self.assertEqual(got["dependency-groups"]["test"], {"pytest": ">=7"})
        self.assertEqual(got["members"], ["packages/*"])

    def test_table_license(self):
        text = self.manifest("""
[project]
name = "pkg"
license = {text = "MIT"}
""")
        self.assertEqual(text["license"], {"text": "MIT", "file": ""})

        file = self.manifest("""
[project]
name = "pkg"
license = {file = "LICENSE"}
""")
        self.assertEqual(file["license"], {"text": "", "file": "LICENSE"})

    def test_missing_fields(self):
        got = self.manifest("""
[project]
name = "app"
""")

        self.assertEqual(got["name"], "app")
        self.assertEqual(got["version"], "")
        self.assertEqual(got["description"], "")
        self.assertEqual(got["license"], {"text": "", "file": ""})
        self.assertEqual(got["dependencies"], {})
        self.assertEqual(got["optional-dependencies"], {})
        self.assertEqual(got["dependency-groups"], {})
        self.assertEqual(got["members"], [])

    def test_invalid_license(self):
        directory = self.tempdir()
        path = directory / "pyproject.toml"
        self.write(path, '[project]\nname = "pkg"\nlicense = 1\n')
        with self.assertRaises(ValueError):
            pypi_mcp.package_manifest(str(path))

    def test_info_license(self):
        self.assertEqual(
            pypi_mcp._license_from_info({"license_expression": "MIT", "license": "old"}),
            "MIT",
        )
        self.assertEqual(
            pypi_mcp._license_from_info({"license_expression": "", "license": "MIT"}),
            "MIT",
        )
        self.assertEqual(
            pypi_mcp._license_from_info({"license": "Apache-2.0"}),
            "Apache-2.0",
        )
        self.assertEqual(pypi_mcp._license_from_info({"license": {"text": "MIT"}}), "")
        self.assertEqual(pypi_mcp._license_from_info({}), "")

    def test_project_manifest_single_package(self):
        directory = self.tempdir()
        self.write(directory / "pyproject.toml", '[project]\nname = "app"\nversion = "1.0.0"\n')

        got = pypi_mcp.project_manifest(str(directory))
        self.assertEqual(len(got["packages"]), 1)
        self.assertEqual(Path(got["packages"][0]["path"]), directory / "pyproject.toml")
        self.assertEqual(got["packages"][0]["manifest"]["name"], "app")

    def test_project_manifest_glob(self):
        directory = self.tempdir()
        self.write(directory / "pyproject.toml", """
[project]
name = "monorepo"

[tool.uv.workspace]
members = ["libs/*", "packages/client", "extras/**"]
exclude = ["libs/lib"]
""")
        self.write(directory / "libs" / "app" / "pyproject.toml", """
[project]
name = "app"
dependencies = ["requests>=2.28"]
""")
        self.write(directory / "libs" / "lib" / "pyproject.toml", """
[project]
name = "lib"

[tool.uv.workspace]
members = ["../../other"]
""")
        self.write(directory / "libs" / "empty" / "README.md", "skip")
        self.write(directory / "libs" / "notes.txt", "skip")
        self.write(directory / "packages" / "client" / "pyproject.toml", """
[project]
name = "client"
""")
        self.write(directory / "extras" / "deep" / "pyproject.toml", """
[project]
name = "deep"
""")
        self.write(directory / "other" / "pyproject.toml", """
[project]
name = "other"
""")

        got = pypi_mcp.project_manifest(str(directory))
        paths = [Path(package["path"]) for package in got["packages"]]
        self.assertEqual(paths, [
            directory / "pyproject.toml",
            directory / "libs" / "app" / "pyproject.toml",
            directory / "libs" / "lib" / "pyproject.toml",
            directory / "packages" / "client" / "pyproject.toml",
        ])
        self.assertEqual(got["packages"][1]["manifest"]["dependencies"]["requests"], ">=2.28")
        self.assertEqual(got["packages"][2]["manifest"]["name"], "lib")
        self.assertEqual(got["packages"][3]["manifest"]["name"], "client")

    def test_project_manifest_missing_directory(self):
        missing = self.tempdir() / "missing"
        with self.assertRaises(FileNotFoundError):
            pypi_mcp.project_manifest(str(missing))

    def test_dependency_freshness(self):
        def lookup(name):
            if name == "missing-pkg":
                raise pypi_mcp.PackageMissing("package not found")
            found = {
                "requests": "2.32.3",
                "pre": "1.0.0a1",
                "preok": "1.0.0a1",
                "pytest": "8.2.0",
                "typing-extensions": "4.12.2",
            }
            if name not in found:
                self.fail(f"unexpected lookup {name}")
            return found[name]

        self.use_lookup(lookup)
        directory = self.tempdir()
        self.write(directory / "pyproject.toml", """
[project]
name = "root"
dependencies = ["requests==2.0.0"]

[tool.uv.workspace]
members = ["client"]
""")
        self.write(directory / "client" / "pyproject.toml", """
[project]
name = "client"
dependencies = [
  "requests>=2.28",
  "missing-pkg>=1",
  "idna",
  "weird @ git+https://example.com/weird.git",
  "pre>=1",
  "preok>=1.0.0a1",
]

[project.optional-dependencies]
dev = ["pytest==8.2.0"]

[dependency-groups]
types = ["typing-extensions>=4"]
""")

        got = pypi_mcp.dependency_freshness(str(directory))
        client = str(directory / "client" / "pyproject.toml")
        root = str(directory / "pyproject.toml")
        self.assertEqual(got["rows"], [
            {
                "path": client,
                "name": "idna",
                "source": "dependencies",
                "range": "",
                "latest": "",
                "status": "inside",
            },
            {
                "path": client,
                "name": "missing-pkg",
                "source": "dependencies",
                "range": ">=1",
                "latest": "",
                "status": "missing",
            },
            {
                "path": client,
                "name": "pre",
                "source": "dependencies",
                "range": ">=1",
                "latest": "1.0.0a1",
                "status": "outside",
            },
            {
                "path": client,
                "name": "preok",
                "source": "dependencies",
                "range": ">=1.0.0a1",
                "latest": "1.0.0a1",
                "status": "inside",
            },
            {
                "path": client,
                "name": "requests",
                "source": "dependencies",
                "range": ">=2.28",
                "latest": "2.32.3",
                "status": "inside",
            },
            {
                "path": client,
                "name": "weird",
                "source": "dependencies",
                "range": "git+https://example.com/weird.git",
                "latest": "",
                "status": "unparsed",
            },
            {
                "path": client,
                "name": "typing-extensions",
                "source": "dependency-groups:types",
                "range": ">=4",
                "latest": "4.12.2",
                "status": "inside",
            },
            {
                "path": client,
                "name": "pytest",
                "source": "optional-dependencies:dev",
                "range": "==8.2.0",
                "latest": "8.2.0",
                "status": "inside",
            },
            {
                "path": root,
                "name": "requests",
                "source": "dependencies",
                "range": "==2.0.0",
                "latest": "2.32.3",
                "status": "outside",
            },
        ])

    def test_dependency_freshness_empty(self):
        def lookup(name):
            self.fail(f"unexpected lookup {name}")

        self.use_lookup(lookup)
        directory = self.tempdir()
        self.write(directory / "pyproject.toml", '[project]\nname = "app"\nversion = "1.0.0"\n')

        got = pypi_mcp.dependency_freshness(str(directory))
        self.assertEqual(got["rows"], [])

    def test_dependency_freshness_lookup_error(self):
        def lookup(name):
            raise RuntimeError("registry down")

        self.use_lookup(lookup)
        directory = self.tempdir()
        self.write(directory / "pyproject.toml", '[project]\ndependencies = ["requests>=2.28"]\n')

        with self.assertRaises(RuntimeError) as caught:
            pypi_mcp.dependency_freshness(str(directory))
        self.assertNotIsInstance(caught.exception, pypi_mcp.PackageMissing)

    def manifest(self, contents):
        directory = self.tempdir()
        path = directory / "pyproject.toml"
        self.write(path, contents)
        return pypi_mcp.package_manifest(str(path))
