# 🔌 Karcytics SDK

[![Documentation](https://img.shields.io/badge/docs-docs.karcytics.ca-blueviolet?style=flat-square)](https://docs.karcytics.ca/sdk/)
[![CI Build Status](https://img.shields.io/github/actions/workflow/status/KalaimaranB/Karcytics-SDK/test_and_lint.yml?branch=main&style=flat-square&label=CI%20build)](https://github.com/KalaimaranB/Karcytics-SDK/actions)
[![License](https://img.shields.io/badge/license-PolyForm%20Noncommercial-blue?style=flat-square)](https://github.com/KalaimaranB/Karcytics-SDK/blob/main/LICENSE)

The Software Development Kit (SDK) and Command-Line Interface (CLI) for building, validating, and signing plugins for the **Karcytics** desktop scientific suite.

---

## 🚀 Key Features

- **Decoupled Architecture**: Build and test PySide6-based scientific plugins independently of the main desktop app.
- **Fail-Safe Dynamic Theme Fallbacks**: Visual components automatically load custom HSL-tailored colors when running standalone inside CI/CD test gates or external visualizers.
- **Merkle-Tree Cryptographic Integrity**: Built-in Ed25519 signing and verification tools to secure user environments against remote execution and tampering.
- **PyPI-Ready Packaging**: Complete declarative `pyproject.toml` config, built to publish natively under the `karcytics-sdk` package.

---

## 🛠️ Installation

Install the SDK directly into your plugin's virtual environment:

```bash
pip install karcytics-sdk
```

*(Or during development, install in editable mode):*
```bash
git clone https://github.com/KalaimaranB/Karcytics-SDK.git
cd Karcytics-SDK
pip install -e .
```

---

## 📦 Creating a Custom Karcytics Plugin

A plugin is a package with three parts: a manifest, a panel, and a script that runs the panel in its own process. `karcytics-sdk bootstrap <folder>` creates a starting point.

### 1. `pyproject.toml`
The manifest. `entry_point` names a `module:function` the Hub calls to get the plugin:
```toml
[project]
name = "my-plugin"
version = "1.0.0"
description = "Counts things."
requires-python = ">=3.11"

[tool.karcytics.plugin]
id = "my_plugin"
display_name = "My Plugin"
min_core_version = "2.0.0"
entry_point = "karcytics_plugins.my_plugin:initialize"
process_model = "isolated"
requires = ["logger"]
authors = [
    { name = "Your Name", role = "Developer", permissions = ["sign_code"] },
]
```

### 2. `src/karcytics_plugins/my_plugin/__init__.py`
The panel is a `PluginBase`, which is a `QWidget`. `get_state` and `set_state` are what undo, redo and saved workflows use:
```python
from dataclasses import dataclass

from PySide6.QtWidgets import QLabel, QVBoxLayout

from karcytics_sdk.plugin import PluginBase, PluginState
from karcytics_sdk.plugin.components import PrimaryButton
from karcytics_sdk.plugin.context import PluginContext


@dataclass
class MyState(PluginState):
    count: int = 0


class MyPanel(PluginBase):
    def __init__(self, plugin_id: str = "my_plugin", parent=None) -> None:
        super().__init__(plugin_id, parent=parent)
        self._state = MyState()
        self.label = QLabel()
        button = PrimaryButton("Count")
        button.clicked.connect(self.count_one)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(button)
        self.set_state(self._state)
        self.push_state()  # where undo goes back to

    def count_one(self) -> None:
        self.set_state(MyState(count=self._state.count + 1))
        self.push_state("Count")  # one undo step

    def get_state(self) -> MyState:
        return self._state

    def set_state(self, state: MyState) -> None:
        self._state = state
        self.label.setText(f"Counted {state.count}")


def initialize(context: PluginContext) -> MyPanel:
    return MyPanel()
```

### 3. `src/karcytics_plugins/my_plugin/ui_daemon.py`
The Hub starts this file with the plugin's own `.venv`, so a plugin's libraries never meet the Hub's:
```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # this plugin's src/

from karcytics_plugins.my_plugin import MyPanel
from karcytics_sdk.plugin import run_ui_daemon

if __name__ == "__main__":
    run_ui_daemon(MyPanel, window_title="My Plugin", plugin_id="my_plugin")
```

Import numpy and other native libraries at the top of this file, before `run_ui_daemon()`: later imports can hang on Windows. Long computations go in an `AnalysisBase` subclass, which knows nothing about Qt (see `docs/Architectural_Design.md`).

---

## 🛡️ Cryptographic Trust Architecture

Karcytics implements a professional-grade **Chain of Trust** to protect laboratory environments:

```
[ Root Authority ] (Hardcoded Core Key)
       │
       ▼ (signs)
[ Developer Key ] (Dev Certificate)
       │
       ▼ (signs)
[ Plugin Manifest ] (Ed25519 Signature + Merkle-Tree Hashes)
```

### 1. Generate Your Cryptographic Identity
```bash
karcytics-sdk init-identity
```
- Local Private Key: `~/.karcytics/dev_private_key.pem`
- Developer Certificate: `~/.karcytics/dev_cert.bin`

### 2. Sign Your Plugin payload
Calculates Merkle-hashes for all your files recursively, excludes development directories automatically, and writes `security.json` and `signature.bin`:
```bash
karcytics-sdk sign <path/to/plugin>
```

### 3. Modularity Compliance Check
Verify your plugin matches QA and security standards:
```bash
karcytics-sdk evaluate <path/to/plugin>
```

### 4. SDK Conformance Report (optional)
Statically check a repo's structure and its use of SDK components, with a file, line, and fix for each finding:
```bash
karcytics-sdk doctor <path/to/plugin>
```
See `docs/Doctor.md` for the rules.

---

## 📘 Standalone Preview Support
Since the SDK decouples all theme components from the desktop core using robust try-except fallbacks, you can instantiate and preview components standalone in development:

```python
import sys
from PySide6.QtWidgets import QApplication
from karcytics_sdk.plugin.components import PrimaryButton

app = QApplication(sys.argv)
widget = PrimaryButton("Preview")  # Styled the same without the main app
widget.show()
sys.exit(app.exec())
```

---

## 📄 License
This project is free for academic and personal use under the [PolyForm Noncommercial License 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0). Commercial use requires a separate paid license (not yet available).
