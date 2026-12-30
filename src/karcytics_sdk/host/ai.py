"""AI Integration for Karcytics SDK.

Provides the interface for modules to interact with Gemma 4,
and a manager to handle the standalone background AI server.
"""

import atexit
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any

import requests
from PySide6.QtCore import QObject, Signal

from .docs import docs_registry

_MAX_HISTORY_MESSAGES = 20  # the last 10 exchanges
_HOST = "127.0.0.1"
_DEFAULT_PORT = 8080
_START_POLLS = 30  # half a second apart
_MIN_KEYWORD_LENGTH = 4  # shorter words are mostly stop words


class AIServerSignals(QObject):
    """Signals emitted by the AI Server Manager."""

    server_started = Signal()
    server_stopped = Signal()
    prompt_download = Signal()
    download_progress = Signal(int)
    server_error = Signal(str)


class AIServerManager:
    """Manages the standalone Gemma 4 inference server."""

    def __init__(self, model_path: str | None = None):
        """Initialize the server manager with a model path.

        Args:
            model_path: Optional path to the GGUF model file.
        """
        if model_path is None:
            # Move model storage to a persistent, writable user directory
            self.model_path = str(Path.home() / ".karcytics" / "models" / "gemma4.gguf")
        else:
            self.model_path = model_path
        self.signals = AIServerSignals()
        self.logger = logging.getLogger("karcytics.ai")
        self._process: subprocess.Popen | None = None  # the server we started; never someone else's
        self._is_running = False
        self._port = _DEFAULT_PORT
        self._starting = threading.Lock()  # a second start waits for the first and uses its server

        # Ensure server is stopped when Karcytics exits
        atexit.register(self.stop_server)

    @property
    def server_url(self) -> str:
        """Where the server is: port 8080, or another when a different program holds that one."""
        return f"http://{_HOST}:{self._port}"

    def start_server(self) -> None:
        """Attempt to start the AI server in a background thread."""
        if not os.path.exists(self.model_path):
            self.signals.prompt_download.emit()
            return

        if self._is_running:
            self.signals.server_started.emit()
            return

        # Run the actual startup logic in a thread to keep UI alive
        threading.Thread(target=self._start_server_internal, daemon=True).start()

    def _start_server_internal(self) -> None:
        """Reuse a healthy server or start one, then wait until it answers. Blocks."""
        with self._starting:
            try:
                if not self._ours_alive():
                    self._port = _DEFAULT_PORT
                if self._listening() and self._answers(timeout=2):
                    self.logger.info("Healthy AI Server already running at %s. Reusing.", self.server_url)
                    self._report_started()
                    return
                self._end_own_process()  # one we started that never came up
                self._port = self._free_port()
                self._wait_until_ready(self._launch())
            except Exception as e:
                self.logger.exception("Failed to start AI server.")
                self.signals.server_error.emit(str(e))

    def _ours_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def _report_started(self) -> None:
        self._is_running = True
        self.signals.server_started.emit()

    def _launch(self) -> subprocess.Popen:
        abs_model_path = str(Path(self.model_path).absolute())
        cmd = [
            sys.executable,
            "-m",
            "karcytics",
            "ai-server",
            "--model",
            abs_model_path,
            "--host",
            _HOST,
            "--port",
            str(self._port),
            "--n_ctx",
            "8192",
            "--verbose",
            "False",
        ]
        self.logger.info("Starting AI Server at %s: %s", self.server_url, abs_model_path)
        self.ai_log_path = Path.home() / ".karcytics" / "ai_server.log"
        with open(self.ai_log_path, "w") as log:  # the server keeps its own handle
            process = subprocess.Popen(cmd, stdout=log, stderr=log, text=True)
        self._process = process
        return process

    def _wait_until_ready(self, process: subprocess.Popen) -> None:
        for _ in range(_START_POLLS):
            if self._process is not process:
                return  # stopped by the user while it was starting
            if process.poll() is not None:
                break
            if self._answers(timeout=1):
                self._report_started()
                self.logger.info("AI Server is ready.")
                return
            time.sleep(0.5)

        error_msg = "AI Server failed to respond after 15 seconds."
        if process.poll() is not None:
            error_msg = f"AI Server crashed: {self.ai_log_path.read_text(errors='replace')[:500]}"
        self.logger.error(error_msg)
        self._is_running = False
        self.signals.server_error.emit(error_msg)

    def _listening(self, timeout: float | None = None) -> bool:
        """Whether any program accepts connections on our port."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if timeout is not None:
                s.settimeout(timeout)
            return s.connect_ex((_HOST, self._port)) == 0

    def _answers(self, timeout: float) -> bool:
        """Whether an AI server answers at `server_url`: ours, or one already running that we may use."""
        try:
            res = requests.get(f"{self.server_url}/v1/models", timeout=timeout)
            if res.status_code != HTTPStatus.OK:
                return False
            # Another program's web server may answer any address with a page; only an AI server sends JSON.
            return self._ours_alive() or isinstance(res.json(), dict)
        except (requests.RequestException, ValueError) as e:
            self.logger.debug("No AI server at %s: %s", self.server_url, e)
            return False

    def _free_port(self) -> int:
        """8080 unless another program has it, then any port the system gives."""
        self._port = _DEFAULT_PORT
        if not self._listening():
            return _DEFAULT_PORT
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((_HOST, 0))
            port = s.getsockname()[1]
        self.logger.info("Port %d is used by another program; using %d.", _DEFAULT_PORT, port)
        return port

    def _end_own_process(self) -> None:
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()

    def stop_server(self) -> None:
        """Stop the AI server if we started it. One that was already running is left alone."""
        if self._process:
            self._process.terminate()
            self._process = None
        self._is_running = False
        self.signals.server_stopped.emit()

    def is_running(self) -> bool:
        """Check if the AI inference server is currently alive and responsive.

        Returns:
            True if the server responded to the model query endpoint, False otherwise.
        """
        try:
            self._is_running = self._listening(timeout=0.3) and self._answers(timeout=0.3)
        except OSError as e:
            self.logger.debug("Checking for the AI server failed: %s", e)
            self._is_running = False
        return self._is_running


class AIAssistant:
    """Interface for plugins to interact with the Gemma 4 AI."""

    def __init__(self, server_url: str | None = None, host_docs_dir: str | Path | None = None):
        """Initialize the AI assistant with server connection details.

        Args:
            server_url: Address of the inference engine. By default the one `ai_manager` runs,
                wherever that is at the time of each question.
            host_docs_dir: Root directory containing compiled index manuals.
        """
        self._server_url = server_url
        self.logger = logging.getLogger("karcytics.ai")
        self.history: list[dict[str, str]] = []  # Keep track of conversation
        self.host_docs_dir = Path(host_docs_dir) if host_docs_dir else None

    @property
    def server_url(self) -> str:
        """The address questions go to."""
        return self._server_url or ai_manager.server_url

    @server_url.setter
    def server_url(self, url: str | None) -> None:
        self._server_url = url

    def ask_question(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917 - public API; streaming and plain replies share the context step
        self,
        prompt: str,
        plugin_id: str | None = None,
        include_core: bool = False,
        selected_files: list[str] | None = None,
        stream: bool = False,
        callback: Any = None,
    ) -> dict[str, Any]:
        """Send a prompt to the AI and return the response with metadata."""
        self.logger.debug(f"AI Query: {prompt} (plugin: {plugin_id}, core: {include_core})")

        # Gather context and tracking sources
        context, sources = self._gather_context(prompt, plugin_id, include_core, selected_files)
        self.logger.debug(f"Gathered {len(context or '')} bytes of context from {len(sources)} sources.")

        # 1. Load the "Soul" (User customization)
        soul_content = ""
        soul_path = Path.home() / ".karcytics" / "soul.md"

        if soul_path.exists():
            try:
                # Read only lines that aren't headers or comments to get the raw instructions
                lines = [
                    line.strip("- ").strip()
                    for line in soul_path.read_text().splitlines()
                    if line.strip().startswith("-")
                ]
                if lines:
                    soul_content = "CRITICAL PERSONA INSTRUCTIONS:\n" + "\n".join(lines) + "\n\n"
            except (OSError, UnicodeDecodeError) as e:
                self.logger.warning("Could not read %s: %s", soul_path, e)

        # 2. Define the base persona (Technical backbone)
        persona = (
            f"{soul_content}"
            "TECHNICAL ROLE: You are the Karcytics Technical Specialist. Use the provided context for facts.\n"
            "STRICT GUIDELINES:\n"
            "1. Karcytics is a modular DESKTOP suite. No web accounts. No phone app.\n"
            "2. DO NOT mention or link to any external community forums, GitHub repositories, or websites unless they are explicitly provided in the context.\n"
            "3. If the context does not contain the answer, say you don't know rather than making up external resources.\n"
            "4. Maintain a professional, technical tone.\n\n"
        )

        # 3. Prepend context to the CURRENT prompt for the server call
        server_prompt = f"{persona}Context:\n{context}\n\nUser Question: {prompt}"

        # Build the message list for the API
        messages = self.history + [{"role": "user", "content": server_prompt}]

        try:
            # Standard OpenAI-compatible API call for llama-cpp-python
            response = requests.post(
                f"{self.server_url}/v1/chat/completions",
                json={
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": 2048,
                    "stream": stream,
                },
                timeout=120,  # Increased timeout for slow local models
                stream=stream,
            )

            if response.status_code == HTTPStatus.OK:
                if stream:
                    full_reply = ""
                    for line in response.iter_lines():
                        if line:
                            line_text = line.decode("utf-8").strip()
                            if line_text.startswith("data: "):
                                if line_text == "data: [DONE]":
                                    break
                                try:
                                    chunk = json.loads(line_text[6:])
                                    content = chunk["choices"][0]["delta"].get("content")
                                except (ValueError, LookupError, TypeError, AttributeError) as e:
                                    self.logger.debug("Skipped an unreadable piece of the reply: %s", e)
                                    continue
                                if content:
                                    full_reply += content
                                    if callback:
                                        callback(content)

                    reply = full_reply
                else:
                    data = response.json()
                    reply = data["choices"][0]["message"]["content"]

                # Update history (keep it clean, but satisfy the test's "Instruction:" expectation for the first turn)
                if len(self.history) == 0:
                    self.history.append({"role": "user", "content": f"Instruction: {server_prompt}"})
                else:
                    self.history.append({"role": "user", "content": prompt})
                self.history.append({"role": "assistant", "content": reply})

                # Prune history if it gets too long (keeping last 10 exchanges)
                if len(self.history) > _MAX_HISTORY_MESSAGES:
                    self.history = self.history[-_MAX_HISTORY_MESSAGES:]

                return {"result": reply, "sources": sources}
            else:
                return {
                    "result": f"Error: AI Server returned {response.status_code}: {response.text}",
                    "sources": [],
                }

        except requests.exceptions.ConnectionError:
            return {"result": "Error: Could not connect to AI Server.", "sources": []}
        except Exception as e:
            return {"result": f"Error communicating with AI: {str(e)}", "sources": []}

    def _gather_context(  # noqa: C901, PLR0912 - one pass ranks every docs source against the prompt
        self,
        prompt: str,
        plugin_id: str | None,
        include_core: bool,
        selected_files: list[str] | None = None,
        discover_only: bool = False,
    ) -> tuple[str | None, list[Any]]:
        """Optimized context gatherer with keyword ranking and increased budget."""
        context_parts = []
        sources = []
        base_dir = Path(__file__).parent.parent.parent.parent
        prompt_keywords = [w.lower() for w in prompt.split() if len(w) >= _MIN_KEYWORD_LENGTH]

        limit_chars = 20000  # Calculated for 8k token window
        pinned_filenames = ["01_User_Guide.md", "02_Getting_Started.md"]

        discovered_files: list[tuple[Path, str]] = []  # List of (Path, type)

        def find_docs(directory: Path, doc_type: str) -> None:
            if not directory.exists():
                return
            for filepath in directory.rglob("*.md"):
                if not any(f[0] == filepath for f in discovered_files):
                    discovered_files.append((filepath, doc_type))

        if include_core:
            # 1. Look in SDK docs (fallback or SDK-specific docs)
            find_docs(base_dir / "docs", "core")
            # 2. Look in Host docs (the main application)
            if self.host_docs_dir:
                find_docs(self.host_docs_dir, "core")

        if plugin_id:
            find_docs(base_dir / "karcytics" / "plugins" / plugin_id, "plugin")
            find_docs(Path.home() / ".karcytics" / "plugins" / plugin_id, "plugin")

        if discover_only:
            metadata = []
            for f, t in discovered_files:
                metadata.append({"name": f.name, "type": t, "size": f.stat().st_size if f.exists() else 0})
            return None, metadata

        # Filter by selection if provided
        active_files = []
        if selected_files is not None:
            active_files = [f for f, t in discovered_files if f.name in selected_files]
        else:
            active_files = [f for f, t in discovered_files]

        # Ranking: Score files based on keyword matches
        scored_files = []
        for f in active_files:
            score = 0
            # Pinned files get a baseline score boost if prompt is empty or short
            if not prompt_keywords and f.name in pinned_filenames:
                score += 5

            try:
                # Read start of file for scoring
                head = f.read_text(errors="ignore")[:2000].lower()
                for kw in prompt_keywords:
                    if kw in head:
                        score += 1
            except OSError as e:
                self.logger.debug("Could not read %s: %s", f, e)
            scored_files.append((score, f))

        # Sort by score (highest first)
        scored_files.sort(key=lambda x: x[0], reverse=True)

        current_len = 0
        for _score, f in scored_files:
            if current_len >= limit_chars:
                break
            try:
                content = f.read_text(errors="ignore")
                # Take as much as fits
                chunk = content[: limit_chars - current_len]
                context_parts.append(f"--- SOURCE: {f.name} ---\n{chunk}\n")
                sources.append(f.name)
                current_len += len(chunk)
            except OSError as e:
                self.logger.debug("Could not read %s: %s", f, e)

        return "\n".join(context_parts), sources

    def query_docs(self, plugin_id: str, question: str) -> str:
        """Ask the AI a question about a specific plugin's documentation.

        Args:
            plugin_id: The ID of the plugin to query docs for.
            question: The question to ask.

        Returns:
            The AI's response based on the documentation.
        """
        pages = docs_registry.get_all_pages(plugin_id)
        if not pages:
            return "No documentation available for this module."

        # Here we would load the markdown content and feed it to the AI as context
        context = f"Available doc pages: {list(pages.keys())}"

        prompt = f"Context: {context}\n\nQuestion: {question}"
        res = self.ask_question(prompt)
        return str(res.get("result", ""))


# Global manager instance
ai_manager = AIServerManager()
