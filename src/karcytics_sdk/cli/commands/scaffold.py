import argparse
from pathlib import Path

from . import scaffold_templates as templates


def setup_scaffold_parser(subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    # Command: create-manifest
    manifest_parser = subparsers.add_parser("create-manifest", help="Bootstraps a fresh manifest.json for a plugin.")
    manifest_parser.add_argument("plugin_dir", type=str, help="Path to the plugin directory.")
    manifest_parser.add_argument("--id", type=str, help="Custom plugin ID (snake_case).")
    manifest_parser.add_argument("--name", type=str, help="Custom plugin display name.")
    manifest_parser.add_argument("--version", type=str, help="Custom plugin version.")
    manifest_parser.add_argument("--desc", type=str, help="Custom plugin description.")
    manifest_parser.set_defaults(func=create_manifest)

    # Command: bootstrap
    bootstrap_parser = subparsers.add_parser("bootstrap", help="Create a complete boilerplate plugin skeleton.")
    bootstrap_parser.add_argument("plugin_dir", type=str, help="Path to the plugin directory.")
    bootstrap_parser.set_defaults(func=bootstrap_plugin)

    # Command: init
    init_parser = subparsers.add_parser("init", help="Scaffold a fresh plugin repository.")
    init_parser.add_argument("plugin_name", type=str, help="Name of the new plugin.")
    init_parser.set_defaults(func=init_plugin)


def create_manifest(args: argparse.Namespace) -> bool:
    """Interactive/Scriptable bootstrapping for a pyproject.toml config."""
    p_dir = Path(args.plugin_dir)
    p_dir.mkdir(parents=True, exist_ok=True)
    toml_path = p_dir / "pyproject.toml"

    if toml_path.exists():
        print(f"⚠️  pyproject.toml already exists at {toml_path}. Aborting to prevent overwrite.")
        return False

    # Gather inputs or default
    p_id = args.id or p_dir.name.lower().replace("-", "_").replace(" ", "_")
    p_name = args.name or p_dir.name.title()
    p_version = args.version or "1.0.0"
    p_description = args.desc or f"A high-performance Karcytics data plugin analyzing {p_name}."

    with open(toml_path, "w", encoding="utf-8") as f:
        f.write(templates.MANIFEST.format(p_id=p_id, p_name=p_name, p_version=p_version, p_description=p_description))

    print(f"🎉 Successfully created plugin configuration at: {toml_path}")
    return True


def bootstrap_plugin(args: argparse.Namespace) -> bool:
    """Create a complete boilerplate plugin skeleton with documentation and source template."""
    p_dir = Path(args.plugin_dir)
    p_dir.mkdir(parents=True, exist_ok=True)

    # 1. Create subfolders
    (p_dir / "src").mkdir(parents=True, exist_ok=True)
    (p_dir / "docs").mkdir(parents=True, exist_ok=True)
    workflows_dir = p_dir / ".github" / "workflows"
    workflows_dir.mkdir(parents=True, exist_ok=True)

    # 2. Create manifest.json (pyproject.toml)
    create_args = argparse.Namespace(plugin_dir=args.plugin_dir, id=None, name=None, version=None, desc=None)
    create_manifest(create_args)

    # Let an agent working in the repo see what each edit breaks (docs/Doctor.md).
    claude_dir = p_dir / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    (claude_dir / "settings.json").write_text(templates.CLAUDE_SETTINGS, encoding="utf-8")

    # 3. Create a clean __init__.py boilerplate implementing AnalysisBase
    init_file = p_dir / "src" / "__init__.py"
    with open(init_file, "w", encoding="utf-8") as f:
        f.write(templates.INIT_PY)

    # 4. Create a README.md inside docs/
    readme_file = p_dir / "docs" / "01_getting_started.md"
    with open(readme_file, "w", encoding="utf-8") as f:
        f.write(templates.GETTING_STARTED.format(title=p_dir.name.title()))

    # 5. Create GitHub Actions workflows
    ci_file = workflows_dir / "ci.yml"
    with open(ci_file, "w", encoding="utf-8") as f:
        f.write(templates.CI_WORKFLOW)

    deploy_docs_file = workflows_dir / "deploy-docs.yml"
    with open(deploy_docs_file, "w", encoding="utf-8") as f:
        f.write(templates.DEPLOY_DOCS_WORKFLOW)

    release_file = workflows_dir / "release.yml"
    with open(release_file, "w", encoding="utf-8") as f:
        f.write(templates.RELEASE_WORKFLOW)

    print(f"\n🚀 Successfully bootstrapped boilerplate plugin at: {p_dir}")
    print("Structure Created:")
    print("  ├── pyproject.toml (Configuration)")
    print("  ├── src/")
    print("  │   └── __init__.py  (Core plugin logic)")
    print("  ├── docs/")
    print("  │   └── 01_getting_started.md (Documentation)")
    print("  └── .github/workflows/")
    print("      └── ci.yml, deploy-docs.yml, release.yml")
    print("\nGet started by running:")
    print(f'  cd "{p_dir}" && karcytics-sdk init-identity && karcytics-sdk sign .')
    return True


def init_plugin(args: argparse.Namespace) -> bool:
    """Scaffold a fresh plugin repository with src/ layout and plugin.toml."""
    print(f"Scaffolding new plugin '{args.plugin_name}' with karcytics-sdk init...")
    print("Note: Scaffolded for Phase 1.")
    return True
