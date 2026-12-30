"""The files `karcytics-sdk create-manifest` and `bootstrap` write into a new plugin.

MANIFEST and GETTING_STARTED are filled in with `str.format`, so their literal
braces are doubled. The others are written as they are.
"""

MANIFEST = """[project]
name = "{p_name}"
version = "{p_version}"
description = "{p_description}"
readme = "README.md"
requires-python = ">=3.11"
authors = [
  {{ name = "Developer Name" }}
]
dependencies = [
]

[project.optional-dependencies]
dev = [
    "pytest",
    "pytest-qt",
    "ruff",
    "mkdocs-material"
]

[tool.karcytics.plugin]
id = "{p_id}"
min_core_version = "1.4.9"
entry_point = "karcytics_plugins.{p_id}:initialize"
requires = ["task_scheduler", "logger", "event_bus"]
authors = [
  {{ name = "Developer Name", role = "Developer", permissions = ["read_workspace", "write_assets"] }}
]
"""

CLAUDE_SETTINGS = """{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write|MultiEdit",
        "hooks": [{"type": "command", "command": "uv run karcytics-sdk doctor --claude-hook"}]
      }
    ]
  }
}
"""

INIT_PY = """from karcytics_sdk.plugin import AnalysisBase

class CustomAnalysisPlugin(AnalysisBase):
    \"\"\"Boilerplate analysis plugin demonstrating safe SDK interaction.\"\"\"

    def execute(self, workspace_context):
        \"\"\"Executes primary data processing workflow.

        Args:
            workspace_context: The host application environment and loaded data assets.
        \"\"\"
        self.logger.info("Executing custom boilerplate analysis workflow...")

        # Access workspace variables
        assets = workspace_context.get_assets()
        self.logger.info(f"Loaded {len(assets)} raw assets in current workspace.")

        # Complete work and publish progress
        self.publish_progress(100, "Boilerplate execution completed.")
        return {"status": "success", "processed_assets": len(assets)}
"""

GETTING_STARTED = """# Getting Started with {title}

Welcome to your freshly bootstrapped Karcytics plugin!

## Architecture
This plugin is developed using the Karcytics-SDK. It exposes a single data analysis pipeline extending `AnalysisBase`.

## Getting Started
1. Edit `src/__init__.py` to implement your custom data algorithms.
2. Maintain your documentation under the `docs/` folder for local integration with the Karcytics Help Center.
3. Sign your plugin before loading using:
   ```bash
   karcytics-sdk sign .
   ```
"""

CI_WORKFLOW = """name: CI — Tests & Lint

on:
  push:
    branches: [main, develop]
  pull_request:

jobs:
  test:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [ubuntu-latest, macos-latest, windows-latest]
    steps:
      - uses: actions/checkout@v4
      - name: Install uv
        uses: astral-sh/setup-uv@v2
        with:
          version: "latest"
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Install system Qt deps (Ubuntu)
        if: matrix.os == 'ubuntu-latest'
        run: sudo apt-get update && sudo apt-get install -y libegl1 libxkbcommon-x11-0 libxcb-cursor0
      - name: Install dependencies
        run: |
          uv sync
          uv pip install git+https://github.com/KalaimaranB/Karcytics-SDK.git
        shell: bash
      - name: Run tests
        run: uv run pytest tests/ -v
        env:
          QT_QPA_PLATFORM: offscreen
        shell: bash

  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Install uv
        uses: astral-sh/setup-uv@v2
        with:
          version: "latest"
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: uv pip install --system ruff
      - run: ruff check src/ tests/
"""

DEPLOY_DOCS_WORKFLOW = """name: Deploy Documentation

on:
  push:
    branches:
      - main
  workflow_dispatch:

permissions:
  contents: write

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Configure Git Credentials
        run: |
          git config user.name github-actions[bot]
          git config user.email 41898282+github-actions[bot]@users.noreply.github.com
      - name: Install uv
        uses: astral-sh/setup-uv@v2
        with:
          version: "latest"
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: echo "cache_id=$(date --utc '+%V')" >> $GITHUB_ENV
      - uses: actions/cache@v4
        with:
          key: mkdocs-material-${{ env.cache_id }}
          path: .cache
          restore-keys: |
            mkdocs-material-
      - name: Install dependencies
        run: |
          uv pip install --system mkdocs-material "mkdocstrings[python]"
      - name: Build and Deploy
        env:
          PYTHONPATH: src
        run: mkdocs gh-deploy --force
"""

RELEASE_WORKFLOW = """name: Auto-Release Plugin

on:
  push:
    branches:
      - main

env:
  FORCE_JAVASCRIPT_ACTIONS_TO_NODE24: true

jobs:
  check_version:
    name: Check Version Bump
    runs-on: ubuntu-latest
    outputs:
      changed: ${{ steps.check.outputs.changed }}
      version: ${{ steps.check.outputs.version }}
      plugin_id: ${{ steps.check.outputs.plugin_id }}
      release_notes: ${{ steps.check.outputs.release_notes }}
    steps:
      - name: Checkout Code
        uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Check Version
        id: check
        run: |
          python -c "
import sys
if sys.version_info >= (3, 11):
    import tomllib as toml
else:
    import toml

with open('pyproject.toml', 'rb') as f:
    data = toml.load(f)

project = data.get('project', {})
plugin = data.get('tool', {}).get('karcytics', {}).get('plugin', {})

plugin_id = plugin.get('id', '')
version = project.get('version', '')
release_notes = plugin.get('release_notes', 'No release notes provided.')

import os
import uuid

with open(os.environ['GITHUB_OUTPUT'], 'a') as f:
    f.write(f'plugin_id={plugin_id}\\n')
    f.write(f'version={version}\\n')

    eof_marker = str(uuid.uuid4())
    f.write(f'release_notes<<{eof_marker}\\n')
    f.write(f'{release_notes}\\n')
    f.write(f'{eof_marker}\\n')
"
          VERSION=$(python -c "import tomllib; print(tomllib.load(open('pyproject.toml', 'rb'))['project']['version'])")
          TAG_NAME="v$VERSION"

          if git ls-remote --tags origin | grep -q "refs/tags/$TAG_NAME"; then
            echo "Version $VERSION already released. Skipping build."
            echo "changed=false" >> $GITHUB_OUTPUT
          else
            echo "New version $VERSION detected. Proceeding with release."
            echo "changed=true" >> $GITHUB_OUTPUT
          fi

  release:
    name: Evaluate, Sign & Release
    needs: check_version
    if: needs.check_version.outputs.changed == 'true'
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - name: Checkout Code
        uses: actions/checkout@v4
      - name: Tag Repository
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"
          TAG_NAME="v${{ needs.check_version.outputs.version }}"
          git tag $TAG_NAME
          git push origin $TAG_NAME
      - name: Install uv
        uses: astral-sh/setup-uv@v2
        with:
          version: "latest"
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Install Qt System Dependencies
        run: sudo apt-get update && sudo apt-get install -y libegl1 libxkbcommon-x11-0 libxcb-cursor0
      - name: Install Karcytics SDK
        run: |
          uv pip install --system git+https://github.com/KalaimaranB/Karcytics-SDK.git
      - name: SDK Evaluate Plugin
        run: |
          karcytics-sdk evaluate .
        env:
          QT_QPA_PLATFORM: offscreen
      - name: Execute Project Signing
        run: |
          karcytics-sdk project-sign .
        env:
          KARCYTICS_PROJECT_PRIVATE_KEY: ${{ secrets.KARCYTICS_PROJECT_PRIVATE_KEY }}
          QT_QPA_PLATFORM: offscreen
      - name: Build Release ZIP
        run: |
          PLUGIN_ID="${{ needs.check_version.outputs.plugin_id }}"
          NEW_VERSION="${{ needs.check_version.outputs.version }}"
          ZIP_NAME="${PLUGIN_ID}_v${NEW_VERSION}.zip"
          zip -r "$ZIP_NAME" . \\
            --exclude "*.git*" \\
            --exclude "*tests/*" \\
            --exclude "*__pycache__/*" \\
            --exclude "*.venv/*" \\
            --exclude "*.plugin_venv/*" \\
            --exclude "*.DS_Store" \\
            --exclude "*.pem" \\
            --exclude "*.key" \\
            --exclude "*.pytest_cache/*" \\
            --exclude "*.github/*"
      - name: Create GitHub Release
        uses: softprops/action-gh-release@v2
        with:
          tag_name: "v${{ needs.check_version.outputs.version }}"
          name: "${{ needs.check_version.outputs.plugin_id }} v${{ needs.check_version.outputs.version }}"
          body: |
            ### Release Notes
            ${{ needs.check_version.outputs.release_notes }}

            ---
            *Auto-generated changes below:*
          generate_release_notes: true
          files: "${{ needs.check_version.outputs.plugin_id }}_v${{ needs.check_version.outputs.version }}.zip"
      - name: Checkout Karcytics-Distribution
        uses: actions/checkout@v4
        with:
          repository: KalaimaranB/Karcytics-Distribution
          token: ${{ secrets.DIST_PAT }}
          path: dist-repo
      - name: Update registry.json
        run: |
          cd dist-repo
          python3 - <<'EOF2'
          import json, sys
          with open("registry.json") as f:
              reg = json.load(f)
          plugin_id = "${{ needs.check_version.outputs.plugin_id }}"
          new_version = "${{ needs.check_version.outputs.version }}"
          tag_name = f"v{new_version}"
          zip_name = f"{plugin_id}_{tag_name}.zip"
          download_url = f"https://github.com/${{ github.repository }}/releases/download/{tag_name}/{zip_name}"
          if plugin_id in reg.get("plugins", {}):
              reg["plugins"][plugin_id]["version"] = new_version
              reg["plugins"][plugin_id]["download_url"] = download_url
              with open("registry.json", "w") as f:
                  json.dump(reg, f, indent=2)
              print(f"Updated {plugin_id} in registry.json")
          else:
              print(f"Error: {plugin_id} not found in registry.json")
              sys.exit(1)
          EOF2
      - name: Open Registry Update PR
        uses: peter-evans/create-pull-request@v6
        with:
          token: ${{ secrets.DIST_PAT }}
          path: dist-repo
          branch: "auto/update-${{ needs.check_version.outputs.plugin_id }}-v${{ needs.check_version.outputs.version }}"
          title: "chore: bump ${{ needs.check_version.outputs.plugin_id }} to v${{ needs.check_version.outputs.version }}"
          commit-message: "chore: bump ${{ needs.check_version.outputs.plugin_id }} to ${{ needs.check_version.outputs.version }}"
          body: |
            ## Automated Registry Update
            Plugin **`${{ needs.check_version.outputs.plugin_id }}`** was released at tag `v${{ needs.check_version.outputs.version }}`.
            ### Developer Release Notes
            > ${{ needs.check_version.outputs.release_notes }}

            This PR updates `registry.json` with the latest version.
            > ⚠️ **Review before merging:** Verify the download URL is correct and the ZIP is valid.
          add-paths: registry.json
"""
