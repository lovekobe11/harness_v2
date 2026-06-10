"""Tool registry and sandbox execution for Harness V2.

Provides tools that agents can invoke: file operations, Python execution,
shell commands, and directory listing. All operations are sandboxed.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from core.config import ToolsConfig
from core.guard import is_safe, validate_file_path

logger = logging.getLogger("harness")

# Type for tool functions
ToolFunc = Callable[..., dict[str, Any]]


class ToolRegistry:
    """Registry of tools available to agents.

    Tools are functions that take keyword arguments and return a result dict
    with at least a "result" key.
    """

    def __init__(self, config: ToolsConfig, workspace_dir: str | Path) -> None:
        self.config = config
        self.workspace_dir = Path(workspace_dir).resolve()
        self._tools: dict[str, ToolFunc] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        """Register the built-in tool set."""
        self.register("write_file", self._write_file)
        self.register("read_file", self._read_file)
        self.register("list_files", self._list_files)
        self.register("run_python", self._run_python)
        if self.config.shell_enabled:
            self.register("run_shell", self._run_shell)
        self.register("search_files", self._search_files)
        self.register("calc", self._calc)

    def register(self, name: str, func: ToolFunc) -> None:
        """Register a tool by name."""
        self._tools[name] = func

    def get(self, name: str) -> ToolFunc | None:
        """Get a tool by name."""
        return self._tools.get(name)

    def names(self) -> list[str]:
        """Return all registered tool names."""
        return list(self._tools.keys())

    def execute(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """Execute a tool by name with given arguments.

        Returns:
            Dict with "result" key on success, or "error" key on failure.
        """
        func = self._tools.get(name)
        if not func:
            return {"error": f"Unknown tool: {name}. Available: {self.names()}"}
        try:
            return func(**kwargs)
        except Exception as e:
            logger.error(f"Tool {name} failed: {e}")
            return {"error": str(e)}

    def _safe_path(self, path: str) -> Path:
        """Resolve a path and ensure it's within the workspace."""
        resolved = Path(path)
        if not resolved.is_absolute():
            resolved = self.workspace_dir / resolved
        resolved = resolved.resolve()

        safe, reason = validate_file_path(str(resolved), [str(self.workspace_dir)])
        if not safe:
            raise PermissionError(reason)
        return resolved

    def _write_file(self, filename: str, content: str) -> dict[str, Any]:
        """Write content to a file within the workspace."""
        path = self._safe_path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        logger.debug(f"Written {len(content)} bytes to {path}")
        return {"result": f"Written {len(content)} bytes to {filename}", "path": str(path)}

    def _read_file(self, filename: str) -> dict[str, Any]:
        """Read content from a file within the workspace."""
        path = self._safe_path(filename)
        if not path.exists():
            return {"error": f"File not found: {filename}"}
        content = path.read_text(encoding="utf-8")
        return {"result": content, "path": str(path)}

    def _list_files(self, directory: str = ".") -> dict[str, Any]:
        """List files and directories within the workspace."""
        path = self._safe_path(directory)
        if not path.exists():
            return {"error": f"Directory not found: {directory}"}
        if not path.is_dir():
            return {"error": f"Not a directory: {directory}"}

        entries = []
        for item in sorted(path.rglob("*")):
            rel = item.relative_to(self.workspace_dir)
            if item.is_file():
                size = item.stat().st_size
                entries.append(f"  {rel} ({size} bytes)")
            else:
                entries.append(f"  {rel}/")

        tree = "\n".join(entries) if entries else "(empty directory)"
        return {"result": tree}

    def _run_python(
        self,
        filename: str | None = None,
        content: str | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        """Execute a Python script within the workspace.

        Args:
            filename: Path to the Python script (relative to workspace).
            content: Inline Python code to execute (written to a temp file).
            timeout: Execution timeout in seconds.
        """
        import tempfile

        if content is not None:
            # Write inline code to a temp file inside the workspace
            tmp_path = self.workspace_dir / "_tmp_run.py"
            tmp_path.write_text(content, encoding="utf-8")
            path = tmp_path
        elif filename is not None:
            path = self._safe_path(filename)
            if not path.exists():
                return {"error": f"Script not found: {filename}"}
        else:
            return {"error": "run_python requires either 'filename' or 'content'"}

        timeout = timeout or self.config.python_timeout
        try:
            result = subprocess.run(
                [sys.executable, str(path)],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(self.workspace_dir),
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            output = {
                "stdout": result.stdout[-5000:] if len(result.stdout) > 5000 else result.stdout,
                "stderr": result.stderr[-3000:] if len(result.stderr) > 3000 else result.stderr,
                "return_code": result.returncode,
            }
            if result.returncode == 0:
                output["result"] = "Script executed successfully"
            else:
                output["result"] = f"Script exited with code {result.returncode}"
            return output

        except subprocess.TimeoutExpired:
            return {"error": f"Script timed out after {timeout}s", "result": "timeout"}
        except Exception as e:
            return {"error": str(e), "result": "execution_error"}
        finally:
            # Clean up temp file if we created one
            if content is not None:
                try:
                    (self.workspace_dir / "_tmp_run.py").unlink(missing_ok=True)
                except OSError:
                    pass

    def _run_shell(self, command: str, timeout: int | None = None) -> dict[str, Any]:
        """Execute a shell command within the workspace.

        Args:
            command: The shell command to execute.
            timeout: Execution timeout in seconds.
        """
        safe, reason = is_safe(command)
        if not safe:
            return {"error": f"Command blocked: {reason}", "result": "blocked"}

        timeout = timeout or self.config.shell_timeout
        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(self.workspace_dir),
            )
            output = {
                "stdout": result.stdout[-5000:] if len(result.stdout) > 5000 else result.stdout,
                "stderr": result.stderr[-3000:] if len(result.stderr) > 3000 else result.stderr,
                "return_code": result.returncode,
            }
            if result.returncode == 0:
                output["result"] = "Command executed successfully"
            else:
                output["result"] = f"Command exited with code {result.returncode}"
            return output

        except subprocess.TimeoutExpired:
            return {"error": f"Command timed out after {timeout}s", "result": "timeout"}
        except Exception as e:
            return {"error": str(e), "result": "execution_error"}

    def _search_files(self, pattern: str, directory: str = ".") -> dict[str, Any]:
        """Search for files matching a glob pattern within the workspace."""
        path = self._safe_path(directory)
        if not path.exists():
            return {"error": f"Directory not found: {directory}"}

        matches = list(path.glob(pattern))
        if not matches:
            return {"result": "No matches found", "matches": []}

        results = []
        for m in sorted(matches)[:50]:  # Cap at 50 results
            rel = m.relative_to(self.workspace_dir)
            results.append(str(rel))

        return {"result": f"Found {len(matches)} matches", "matches": results}

    def _calc(self, expression: str) -> dict[str, Any]:
        """Evaluate a mathematical expression safely."""
        try:
            # Only allow basic math operations
            allowed = set("0123456789+-*/().% ")
            if not all(c in allowed for c in expression):
                return {"error": "Expression contains disallowed characters"}
            result = eval(expression, {"__builtins__": {}}, {})
            return {"result": str(result)}
        except Exception as e:
            return {"error": f"Calculation error: {e}"}

    def get_tool_descriptions(self) -> str:
        """Return a human-readable description of available tools."""
        descriptions = {
            "write_file": 'Write content to a file. Args: {"filename": "path/to/file", "content": "file contents"}',
            "read_file": 'Read a file. Args: {"filename": "path/to/file"}',
            "list_files": 'List files in a directory. Args: {"directory": "."}',
            "run_python": 'Run a Python script. Args: {"filename": "script.py"} or {"content": "print(1)"}',
            "run_shell": 'Run a shell command. Args: {"command": "ls -la"}',
            "search_files": 'Find files by glob pattern. Args: {"pattern": "*.py", "directory": "."}',
            "calc": 'Evaluate a math expression. Args: {"expression": "2 + 2"}',
        }
        lines = ["Available tools:"]
        for name in self._tools:
            desc = descriptions.get(name, "No description")
            lines.append(f"  - {name}: {desc}")
        return "\n".join(lines)
