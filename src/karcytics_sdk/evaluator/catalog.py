"""Qt/stdlib constructs that have an SDK equivalent, and what that equivalent is.

This is the evaluator's knowledge of "the SDK already provides this". Adding
a component to the SDK should come with a row here. Only list a Qt class
when the SDK has a real drop-in for it - e.g. there is no SDK checkbox, so
`QCheckBox` is deliberately absent.
"""

from __future__ import annotations

_COMPONENTS = "karcytics_sdk.plugin"
_DIALOGS = "karcytics_sdk.plugin.dialogs"

# Raw Qt widget class -> the SDK component(s) to use instead.
WIDGET_EQUIVALENTS: dict[str, str] = {
    "QPushButton": (
        f"BioButton / PrimaryButton / SecondaryButton / DangerButton "
        f"(compact=True for a toolbar, form or stepper button; BioToggleButton for a "
        f"checkable one) from {_COMPONENTS}"
    ),
    "QComboBox": f"BioComboBox from {_COMPONENTS}",
    "QSpinBox": f"BioSpinBox from {_COMPONENTS}",
    "QDoubleSpinBox": f"BioDoubleSpinBox from {_COMPONENTS}",
    "QLineEdit": f"BioLineEdit from {_COMPONENTS}",
    "QListWidget": f"BioListWidget from {_COMPONENTS}",
    "QTableWidget": f"BioTableWidget from {_COMPONENTS}",
    "QSplitter": f"BioSplitter from {_COMPONENTS}",
    "QScrollArea": f"BioScrollArea from {_COMPONENTS}",
    "QProgressDialog": "BioProgressDialog from karcytics_sdk.plugin.components",
}

# Raw Qt dialog class -> {static method -> SDK helper}. The "" key is the
# remedy for instantiating the class directly.
DIALOG_EQUIVALENTS: dict[str, dict[str, str]] = {
    "QMessageBox": {
        "": f"show_info / show_warning / show_error / ask_yes_no / ask_ok_cancel / confirm_destructive from {_DIALOGS}",
        "information": f"show_info() from {_DIALOGS}",
        "about": f"show_info() from {_DIALOGS}",
        "warning": f"show_warning() from {_DIALOGS}",
        "critical": f"show_error() from {_DIALOGS}",
        "question": f"ask_yes_no() or ask_ok_cancel() from {_DIALOGS}",
    },
    "QFileDialog": {
        "getOpenFileName": f"get_image_path() from {_DIALOGS} when selecting an image",
        "getOpenFileNames": f"get_image_paths() from {_DIALOGS} when selecting images",
        "getSaveFileName": f"get_save_path() from {_DIALOGS}",
        "getExistingDirectory": f"get_directory() from {_DIALOGS}",
    },
    "QInputDialog": {
        "getText": f"get_text() from {_DIALOGS}",
        "getInt": f"get_number() from {_DIALOGS}",
        "getDouble": f"get_double() from {_DIALOGS}",
    },
}

# Dialog methods whose SDK helper only covers part of what the Qt call can do
# (the SDK's open-file helpers are image-only), so a hit is advisory.
PARTIAL_DIALOG_METHODS = {"getOpenFileName", "getOpenFileNames"}

# Signal/slot declarators, under either binding's spelling.
SIGNAL_DECLARATORS = {"Signal", "Slot", "pyqtSignal", "pyqtSlot"}

# Qt threading primitives a plugin should not drive by hand.
QT_THREAD_CLASSES = {"QThread", "QRunnable", "QThreadPool"}

# Fully-qualified stdlib concurrency primitives.
PY_THREAD_CALLABLES = {
    "threading.Thread",
    "concurrent.futures.ThreadPoolExecutor",
    "concurrent.futures.ProcessPoolExecutor",
    "concurrent.futures.thread.ThreadPoolExecutor",
    "concurrent.futures.process.ProcessPoolExecutor",
    "multiprocessing.Process",
    "multiprocessing.Pool",
}

# Every binding is recognised so the widget/dialog/threading rules still fire
# on unmigrated code; only SUPPORTED_QT_BINDING is acceptable to import.
SUPPORTED_QT_BINDING = "PySide6"
QT_BINDINGS = (SUPPORTED_QT_BINDING, "PyQt6", "PyQt5", "PySide2")
HUB_PACKAGE = "karcytics"
SDK_PACKAGE = "karcytics_sdk"

# SDK exports that are QObjects (classes or instances) without being widgets:
# importing one into analysis/ brings Qt in by the back door, which KS202's
# import check cannot see. Kept in step with the package by a unit test.
QT_BACKED_SDK_EXPORTS = {
    "AcademyStepDriver",
    "AgentActivity",
    "AnalysisWorker",
    "Debouncer",
    "DirtyTrackingGraphicsScene",
    "LocalTaskScheduler",
    "OneShotWorkerThread",
    "PluginDaemon",
    "PluginSignals",
    "PluginUIDaemon",
    "RenderPipelineController",
}

# Imports that show a module is UI code (KS330): the Qt bindings, the plotting
# libraries, and the SDK's UI-facing modules and names.
UI_LIBRARIES = ("PySide6", "shiboken6", "matplotlib", "pyqtgraph", "vispy")
SDK_UI_MODULES = (
    "components",
    "dialogs",
    "theme",
    "rendering",
    "ribbon",
    "toast",
    "menu_builder",
    "tutorial",
    "academy",
    "image_view",
    "draggable",
    "effects",
    "citation_widgets",
    "question_panel",
    "wizard",
    "base",
)
SDK_UI_NAMES = {"PluginBase", "Colors", "Fonts", "theme_manager", "apply_component_style", "ThemedToolbarContainer"}
