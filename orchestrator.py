#!/usr/bin/env python3
"""Local viewer companion for launching configured agents and controlling humans."""

from __future__ import annotations

import argparse
import codecs
import json
import os
import re
import selectors
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import urlopen

if os.name != "nt":
    import pty

ROOT = Path(__file__).resolve().parent
AGENTS_DIR = ROOT / "agents"
HOST = "127.0.0.1"
HTTP_PORT = int(os.environ.get("GEOMATES_VIEWER_PORT", "8765"))
GAME_HOST = os.environ.get("GEOMATES_AGENT_HOST", "127.0.0.1")
GAME_PORT = int(os.environ.get("GEOMATES_AGENT_PORT", "45678"))
GAME_GUI_PORT = int(os.environ.get("GEOMATES_GAME_GUI_PORT", "8000"))
GAME_HEALTH_PORT = int(os.environ.get("GEOMATES_HEALTH_PORT", "8001"))
GAME_IMAGE = os.environ.get("GEOMATES_IMAGE", "geomates:latest")
SERVER_START_TIMEOUT = 120
AGENT_START_DELAY = 1 #  Delay between starting agents to avoid race conditions in the game server
SIDECAR_START_DELAY = 2 #Delay between starting main agents and their sidecars to avoid race conditions in the game serve
MAX_REQUEST_BYTES = 16_384
MAX_LOG_LINES = 50000
ROLE_PATTERN = re.compile(r"\(:playing\s+(disc|rect|unknown)\)", re.IGNORECASE)
UNEXPANDED_ENV_PATTERN = re.compile(r"\$\{[^}]+\}")


def configuration_environment() -> dict[str, str]:
    environment = dict(os.environ)
    if not environment.get("GEOMATES_ACTR_HOME"):
        environment["GEOMATES_ACTR_HOME"] = str(ROOT / "actr7.x")
    if not environment.get("GEOMATES_PYTHON"):
        environment["GEOMATES_PYTHON"] = sys.executable
    return environment


def expand_config_value(value: str) -> str:
    expanded = Template(value).safe_substitute(configuration_environment())
    unresolved = UNEXPANDED_ENV_PATTERN.search(expanded)
    if unresolved:
        variable = unresolved.group(0)[2:-1]
        if variable == "GEOMATES_ACTR_HOME":
            raise ValueError(
                f"ACT-R source path is not configured. Put the ACT-R source folder in {ROOT / 'actr7.x'}, "
                "or set GEOMATES_ACTR_HOME."
            )
        raise ValueError(f"Required environment variable {variable} is not set.")
    return expanded


def profile_requirements(
    manifest: dict[str, Any],
    profile_dir: Path | None = None,
) -> tuple[bool, str | None]:
    command = manifest.get("command")
    if not isinstance(command, str) or not command.strip():
        return False, "The agent's `command` must name an executable."
    try:
        command = expand_config_value(command)
    except ValueError as exc:
        return False, str(exc)
    command_path = Path(command)
    if command_path.is_absolute():
        executable_available = command_path.is_file()
    elif command_path.parent != Path(".") and profile_dir is not None:
        executable_available = (profile_dir / command_path).is_file()
    else:
        executable_available = shutil.which(command) is not None
    if not executable_available:
        return False, f"Agent executable is unavailable: {command}. Install it or add it to PATH."

    requirements = manifest.get("requires", [])
    if not isinstance(requirements, list) or any(not isinstance(item, str) for item in requirements):
        return False, "The agent's `requires` field must be a list of file paths."
    for requirement in requirements:
        try:
            required_path = Path(expand_config_value(requirement)).expanduser()
        except ValueError as exc:
            return False, str(exc)
        if not required_path.is_absolute() and profile_dir is not None:
            required_path = profile_dir / required_path
        if not required_path.is_file():
            return False, f"Required file not found: {required_path}. Check the agent's installation path."

    sidecars = manifest.get("sidecars", [])
    if not isinstance(sidecars, list):
        return False, "The agent's `sidecars` field must be a list of process objects."
    for index, sidecar in enumerate(sidecars, start=1):
        if not isinstance(sidecar, dict):
            return False, f"Sidecar {index} must be a process object."
        sidecar_command = sidecar.get("command")
        sidecar_args = sidecar.get("args", [])
        if not isinstance(sidecar_command, str) or not sidecar_command.strip():
            return False, f"Sidecar {index} must have a command."
        if not isinstance(sidecar_args, list) or any(not isinstance(arg, str) for arg in sidecar_args):
            return False, f"Sidecar {index} args must be a list of strings."
        try:
            sidecar_command = expand_config_value(sidecar_command)
        except ValueError as exc:
            return False, str(exc)
        sidecar_path = Path(sidecar_command)
        if sidecar_path.is_absolute():
            sidecar_available = sidecar_path.is_file()
        elif sidecar_path.parent != Path(".") and profile_dir is not None:
            sidecar_available = (profile_dir / sidecar_path).is_file()
        else:
            sidecar_available = shutil.which(sidecar_command) is not None
        if not sidecar_available:
            return False, f"Sidecar executable is unavailable: {sidecar_command}."
    return True, None


class Session:
    def __init__(self, session_id: str, kind: str, label: str) -> None:
        self.id = session_id
        self.kind = kind
        self.label = label
        self.profile_id: str | None = None
        self.status = "starting"
        self.role: str | None = None
        self.error: str | None = None
        self.lines: deque[str] = deque(maxlen=MAX_LOG_LINES)
        self.pending_line = ""
        self.lock = threading.Lock()
        self.stop_lock = threading.Lock()
        self.process: subprocess.Popen[bytes] | None = None
        self.sidecars: list[subprocess.Popen[bytes]] = []
        self.connection: socket.socket | None = None
        self.pty_fd: int | None = None
        self.role_text = ""
        self.stopped = False

    def append_output(self, text: str) -> None:
        if not text:
            return
        with self.lock:
            output = self.pending_line + text
            lines = output.splitlines(keepends=True)
            self.pending_line = ""
            if lines and not lines[-1].endswith(("\n", "\r")):
                self.pending_line = lines.pop()
            self.lines.extend(lines)
            match = ROLE_PATTERN.search(self.role_text + text)
            if match:
                self.role = match.group(1).lower()
                self.role_text = ""
            else:
                self.role_text = (self.role_text + text)[-256:]

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "id": self.id,
                "kind": self.kind,
                "label": self.label,
                "profile_id": self.profile_id,
                "status": self.status,
                "role": self.role,
                "error": self.error,
                "output": "".join(self.lines) + self.pending_line,
            }

    def write_input(self, text: str) -> None:
        if self.kind == "human":
            if not self.connection:
                raise RuntimeError("Human player is not connected to the game server.")
            if text not in {"a", "d", "w", "s", "q"}:
                raise ValueError("Unsupported human control.")
            self.connection.sendall(text.encode("ascii"))
            return

        if self.status != "running" or not self.process:
            raise RuntimeError("Agent process is not running.")
        payload = text.encode("utf-8")
        if self.pty_fd is not None:
            os.write(self.pty_fd, payload)
        elif self.process.stdin:
            self.process.stdin.write(payload)
            self.process.stdin.flush()

    def stop(self) -> None:
        with self.stop_lock:
            if self.stopped:
                return
            self.stopped = True
            if self.connection:
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.connection.close()
                self.connection = None
            processes = ([self.process] if self.process else []) + self.sidecars
            for process in processes:
                if process.poll() is None:
                    process.terminate()
            for process in processes:
                if process.poll() is None:
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
                if process.stdin:
                    process.stdin.close()
            if self.pty_fd is not None:
                try:
                    os.close(self.pty_fd)
                except OSError:
                    pass
                self.pty_fd = None
            self.status = "stopped"


sessions: dict[str, Session] = {}
active_players: list[str] = []
sessions_lock = threading.RLock()


def discover_profiles() -> list[dict[str, str]]:
    profiles: list[dict[str, str]] = []
    if not AGENTS_DIR.exists():
        return profiles
    for directory in sorted(AGENTS_DIR.iterdir()):
        manifest_path = directory / "agent.json"
        if not directory.is_dir() or not manifest_path.is_file():
            continue
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("agent.json must contain a JSON object.")
            if not isinstance(manifest.get("command"), str) or not isinstance(manifest.get("args", []), list):
                raise ValueError("agent.json needs a string command and an args array.")
            if any(not isinstance(arg, str) for arg in manifest.get("args", [])):
                raise ValueError("Every argument in agent.json must be a string.")
            if not isinstance(manifest.get("environment", {}), dict):
                raise ValueError("The agent environment in agent.json must be an object.")
            available, reason = profile_requirements(manifest, directory)
            profile = {
                "id": directory.name,
                "name": str(manifest.get("name", directory.name)),
                "available": available,
            }
            if reason:
                profile["reason"] = reason
            profiles.append(profile)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            print(f"Skipping invalid agent profile {manifest_path}: {exc}", file=sys.stderr)
    return profiles


def launch_agent(profile_id: str) -> Session:
    profile_dir = (AGENTS_DIR / profile_id).resolve()
    if profile_dir.parent != AGENTS_DIR.resolve():
        raise ValueError("Invalid agent profile.")
    manifest_path = profile_dir / "agent.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"Invalid agent configuration in {manifest_path}.")
    command = manifest.get("command")
    args = manifest.get("args", [])
    if not isinstance(command, str) or not command.strip() or not isinstance(args, list):
        raise ValueError(f"Invalid command configuration in {manifest_path}.")
    if any(not isinstance(arg, str) for arg in args):
        raise ValueError(f"Every argument in {manifest_path} must be a string.")
    command = expand_config_value(command)
    expanded_args = [expand_config_value(arg) for arg in args]
    command_path = Path(command)
    if command_path.is_absolute() and (not command_path.is_file()):
        raise ValueError(f"Configured executable does not exist: {command}")
    env = os.environ.copy()
    configured_environment = manifest.get("environment", {})
    if not isinstance(configured_environment, dict):
        raise ValueError(f"Agent environment in {manifest_path} must be an object.")
    for key, value in configured_environment.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("Agent environment values must be strings.")
        env[key] = expand_config_value(value)
    available, reason = profile_requirements(manifest, profile_dir)
    if not available:
        raise ValueError(reason or f"Requirements for agent '{profile_id}' are not met.")

    session = Session(uuid.uuid4().hex, "agent", str(manifest.get("name", profile_id)))
    session.profile_id = profile_id
    argv = [command, *expanded_args]
    sidecar_argvs = []
    for sidecar in manifest.get("sidecars", []):
        sidecar_command = expand_config_value(sidecar["command"])
        sidecar_args = [expand_config_value(arg) for arg in sidecar.get("args", [])]
        sidecar_argvs.append([sidecar_command, *sidecar_args])
    if os.name == "nt":
        process = subprocess.Popen(
            argv, cwd=profile_dir, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
        )
    else:
        master_fd, slave_fd = pty.openpty()
        try:
            process = subprocess.Popen(
                argv, cwd=profile_dir, env=env, stdin=slave_fd,
                stdout=slave_fd, stderr=slave_fd, close_fds=True, shell=False,
            )
        except Exception:
            os.close(master_fd)
            os.close(slave_fd)
            raise
        os.close(slave_fd)
        session.pty_fd = master_fd
    session.process = process
    try:
        for sidecar_argv in sidecar_argvs:
            time.sleep(SIDECAR_START_DELAY)
            sidecar = subprocess.Popen(
                sidecar_argv, cwd=profile_dir, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False,
            )
            session.sidecars.append(sidecar)
    except Exception:
        session.stop()
        raise
    session.status = "running"
    if os.name == "nt":
        threading.Thread(target=read_pipe_output, args=(session, process), daemon=True).start()
    else:
        threading.Thread(target=read_pty_output, args=(session, session.pty_fd), daemon=True).start()
    for sidecar in session.sidecars:
        threading.Thread(target=read_pipe_output, args=(session, sidecar), daemon=True).start()
    with sessions_lock:
        sessions[session.id] = session
        active_players.append(session.id)
    return session


def read_pipe_output(session: Session, process: subprocess.Popen[bytes]) -> None:
    assert process.stdout is not None
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    try:
        while True:
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                break
            session.append_output(decoder.decode(chunk))
        session.append_output(decoder.decode(b"", final=True))
    finally:
        process.stdout.close()
    if not session.stopped:
        session.stop()
        session.status = "exited"


def read_pty_output(session: Session, master_fd: int) -> None:
    selector = selectors.DefaultSelector()
    selector.register(master_fd, selectors.EVENT_READ)
    try:
        while not session.stopped:
            if not selector.select(timeout=0.5):
                if session.process and session.process.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master_fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            session.append_output(chunk.decode("utf-8", errors="replace"))
    finally:
        selector.close()
    if not session.stopped:
        session.stop()
        session.status = "exited"


def connect_human() -> Session:
    session = Session(uuid.uuid4().hex, "human", "Human player")
    try:
        session.connection = socket.create_connection((GAME_HOST, GAME_PORT), timeout=5)
        session.connection.settimeout(0.5)
        session.status = "running"
    except OSError as exc:
        raise RuntimeError(f"Could not connect to game server at {GAME_HOST}:{GAME_PORT}: {exc}") from exc
    with sessions_lock:
        sessions[session.id] = session
        active_players.append(session.id)
    threading.Thread(target=read_human_output, args=(session,), daemon=True).start()
    return session


def read_human_output(session: Session) -> None:
    assert session.connection is not None
    while not session.stopped:
        try:
            data = session.connection.recv(4096)
            if not data:
                break
            session.append_output(data.decode("utf-8", errors="replace"))
        except socket.timeout:
            continue
        except OSError:
            break
    if not session.stopped:
        session.status = "disconnected"


def start_players(players: list[str]) -> list[dict[str, Any]]:
    global active_players
    validate_players(players)
    stop_all()
    active_players = []
    started: list[Session] = []
    agents_started = 0
    try:
        for selected in players:
            if selected == "human":
                started.append(connect_human())
            elif selected.startswith("agent:"):
                if agents_started:
                    time.sleep(AGENT_START_DELAY)
                started.append(launch_agent(selected.removeprefix("agent:")))
                agents_started += 1
            else:
                raise ValueError(f"Unknown player selection: {selected}")
        return [session.snapshot() for session in started]
    except Exception:
        for session in started:
            session.stop()
        with sessions_lock:
            active_players = []
        raise


def validate_players(players: list[str]) -> None:
    if len(players) != 2:
        raise ValueError("Select one controller for each of the two players.")
    available_profiles = {
        profile["id"] for profile in discover_profiles() if profile["available"]
    }
    for selected in players:
        if selected == "human":
            continue
        if not selected.startswith("agent:") or selected.removeprefix("agent:") not in available_profiles:
            raise ValueError(f"Unknown or unavailable player selection: {selected}")


def reset_game(players: list[str]) -> list[dict[str, Any]]:
    validate_players(players)
    container = guided_game_server_container()
    stop_all()
    restart_guided_game_server(container)
    return start_players(players)


def stop_all() -> None:
    global active_players
    with sessions_lock:
        to_stop = [sessions[session_id] for session_id in active_players if session_id in sessions]
        active_players = []
    for session in to_stop:
        session.stop()


def route_human_key(key: str) -> None:
    with sessions_lock:
        human_sessions = [
            sessions[session_id] for session_id in active_players
            if session_id in sessions and sessions[session_id].kind == "human"
        ]
    if len(human_sessions) == 2:
        if key in {"a", "d", "w", "s"}:
            target_role = "disc"
            command = key
        elif key in {"ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"}:
            target_role = "rect"
            command = {
                "ArrowLeft": "a", "ArrowRight": "d",
                "ArrowUp": "w", "ArrowDown": "s",
            }[key]
        else:
            return
    else:
        if key not in {"a", "d", "w", "s"}:
            return
        target_role = None
        command = key
    candidates = human_sessions
    if target_role:
        candidates = [session for session in human_sessions if session.role == target_role]
    elif len(human_sessions) == 1:
        candidates = human_sessions
    if len(candidates) != 1 or candidates[0].status != "running":
        return
    candidates[0].write_input(command)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        #Possible to enable logging of requests for debugging from the viewer html request 
        #print(f"{self.address_string()} - {fmt % args}")
        pass

    def send_json(self, status: int, value: Any) -> None:
        payload = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_REQUEST_BYTES:
            raise ValueError("Request body is too large.")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Request JSON must be an object.")
        return data

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/agents":
            self.send_json(200, {"agents": discover_profiles()})
            return
        if path == "/api/state":
            with sessions_lock:
                current = [sessions[session_id].snapshot() for session_id in active_players if session_id in sessions]
            self.send_json(200, {"sessions": current, "players": len(active_players)})
            return
        if path == "/":
            self.path = "/viewer.html"
        elif path not in {"/viewer.html", "/overview_architecture.png"}:
            self.send_error(404, "Not found.")
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            data = self.read_json()
            if path == "/api/reset":
                players = data.get("players")
                if not isinstance(players, list) or any(not isinstance(player, str) for player in players):
                    raise ValueError("Players must be a list of two selections.")
                self.send_json(200, {"sessions": reset_game(players)})
                return
            if path == "/api/start":
                players = data.get("players")
                if not isinstance(players, list) or any(not isinstance(player, str) for player in players):
                    raise ValueError("Players must be a list of two selections.")
                self.send_json(200, {"sessions": start_players(players)})
                return
            if path == "/api/stop":
                session_id = data.get("id")
                with sessions_lock:
                    session = sessions.get(session_id)
                    if not session or session_id not in active_players:
                        raise ValueError("Unknown active session.")
                    active_players.remove(session_id)
                session.stop()
                self.send_json(200, {"stopped": session_id})
                return
            if path == "/api/terminal/input":
                session_id, text = data.get("id"), data.get("text")
                with sessions_lock:
                    session = sessions.get(session_id)
                    if not session or session_id not in active_players:
                        raise ValueError("Unknown active session.")
                if not isinstance(text, str) or len(text) > 4096:
                    raise ValueError("Terminal input must be a string of at most 4096 characters.")
                session.write_input(text)
                self.send_json(200, {"ok": True})
                return
            if path == "/api/control":
                key = data.get("key")
                if not isinstance(key, str):
                    raise ValueError("Control key must be a string.")
                route_human_key(key)
                self.send_json(200, {"ok": True})
                return
            if path == "/api/stop-all":
                stop_all()
                self.send_json(200, {"ok": True})
                return
            self.send_json(404, {"error": "Not found."})
        except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc)})


def game_server_is_ready() -> bool:
    try:
        with urlopen(f"http://{GAME_HOST}:{GAME_HEALTH_PORT}/health", timeout=1) as response:
            return response.status == 200 and response.read(32) == b"OK"
    except (OSError, URLError, TimeoutError):
        return False


def docker_executable() -> str:
    executable = shutil.which("docker")
    if not executable:
        raise RuntimeError(
            "Docker was not found. Install and start Docker Desktop/Engine, or start the game server manually "
            "with `sbcl --script gameserver/geomates.lisp`, then run `python run_viewer.py`."
        )
    return executable


def run_docker(args: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    executable = docker_executable()
    try:
        result = subprocess.run(
            [executable, *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Docker command timed out: docker {' '.join(args)}") from exc
    if args and args[0] == "info" and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(
            "Docker is installed but its engine is not available. Start Docker Desktop/Engine and retry."
            + (f"\nDocker reported: {detail}" if detail else "")
        )
    return result


def build_game_image() -> None:
    executable = docker_executable()
    print(f"Docker image {GAME_IMAGE} is missing; building it now. The first build can take several minutes.")
    try:
        result = subprocess.run(
            [executable, "build", "--tag", GAME_IMAGE, "."],
            cwd=ROOT,
            check=False,
            timeout=900,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Docker image build timed out. Retry `docker build -t geomates:latest .`.") from exc
    if result.returncode != 0:
        raise RuntimeError(
            f"Could not build Docker image {GAME_IMAGE}. Check the Docker output above, then retry "
            "`docker build -t geomates:latest .`."
        )


def wait_for_game_server(timeout: int = SERVER_START_TIMEOUT) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if game_server_is_ready():
            return True
        time.sleep(0.5)
    return game_server_is_ready()


def guided_game_server_container() -> str:
    existing = run_docker([
        "ps",
        "--filter",
        "name=geomates-guided-",
        "--filter",
        "status=running",
        "--format",
        "{{.Names}}",
    ])
    if existing.returncode != 0:
        detail = (existing.stderr or existing.stdout).strip()
        raise RuntimeError(
            "Could not check for a guided game server container."
            + (f"\nDocker reported: {detail}" if detail else "")
        )
    containers = [
        name.strip() for name in existing.stdout.splitlines()
        if name.strip().startswith("geomates-guided-")
    ]
    if not containers:
        raise RuntimeError(
            "Resetting agents requires a running game server started by the guided Docker launcher. "
            "Restart a manually managed game server yourself, or launch GeoMates with "
            "`python run_viewer.py --launch`."
        )
    return containers[0]


def restart_guided_game_server(container: str) -> None:
    result = run_docker(["restart", container], timeout=60)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(
            f"Could not restart game server container {container}."
            + (f"\nDocker reported: {detail}" if detail else "")
        )
    if not wait_for_game_server():
        logs = run_docker(["logs", container]).stdout.strip()
        detail = f"\nRecent server output:\n{logs[-2000:]}" if logs else ""
        raise RuntimeError(
            f"Game server container {container} did not become ready within "
            f"{SERVER_START_TIMEOUT} seconds after restart."
            + detail
        )


def start_or_detect_game_server() -> str | None:
    if game_server_is_ready():
        print(f"Detected a ready game server at {GAME_HOST}:{GAME_HEALTH_PORT}.")
        return None

    docker = docker_executable()
    try:
        daemon = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Docker did not respond. Start Docker Desktop/Engine and retry.") from exc
    if daemon.returncode != 0:
        detail = (daemon.stderr or daemon.stdout).strip()
        raise RuntimeError(
            "Docker is installed but its engine is unavailable. Start Docker Desktop/Engine, or start the game "
            "server manually with `sbcl --script gameserver/geomates.lisp` and run `python run_viewer.py`."
            + (f"\nDocker reported: {detail}" if detail else "")
        )

    existing = run_docker([
        "ps",
        "--filter",
        "name=geomates-guided-",
        "--filter",
        "status=running",
        "--format",
        "{{.Names}}",
    ])
    if existing.returncode != 0:
        detail = (existing.stderr or existing.stdout).strip()
        raise RuntimeError(
            "Could not check for an already-running game server container."
            + (f"\nDocker reported: {detail}" if detail else "")
        )
    existing_containers = existing.stdout.splitlines()
    if existing_containers:
        existing_container = existing_containers[0].strip()
        print(f"Found running game server container {existing_container}; waiting for health...")
        if wait_for_game_server():
            print(f"Game server is ready at {GAME_HOST}:{GAME_PORT}.")
            return None
        logs = run_docker(["logs", existing_container]).stdout.strip()
        detail = f"\nRecent server output:\n{logs[-2000:]}" if logs else ""
        raise RuntimeError(
            f"Game server container {existing_container} is already running, but "
            f"{GAME_HOST}:{GAME_HEALTH_PORT}/health did not become ready within "
            f"{SERVER_START_TIMEOUT} seconds. No duplicate container was started."
            + detail
        )

    image = run_docker(["image", "inspect", GAME_IMAGE])
    if image.returncode != 0:
        build_game_image()

    container_name = f"geomates-guided-{uuid.uuid4().hex[:8]}"
    levels_file = (ROOT / "gameserver" / "levels.lisp").resolve()
    volume = f"{levels_file.as_posix()}:/usr/src/app/gameserver/levels.lisp:ro"
    command = [
        docker,
        "run",
        "--rm",
        "--detach",
        "--name",
        container_name,
        "--publish",
        f"{HOST}:{GAME_GUI_PORT}:8000",
        "--publish",
        f"{HOST}:{GAME_PORT}:45678",
        "--publish",
        f"{HOST}:{GAME_HEALTH_PORT}:8001",
        "--volume",
        volume,
        GAME_IMAGE,
    ]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if "port is already allocated" in detail.lower() or "bind: address already in use" in detail.lower():
            raise RuntimeError(
                f"A required game-server port is already in use (8000, 45678, or {GAME_HEALTH_PORT}). "
                "Stop the process using that port and retry."
                + (f"\nDocker reported: {detail}" if detail else "")
            )
        raise RuntimeError(
            f"Could not start the game server container. Check Docker and image {GAME_IMAGE}."
            + (f"\nDocker reported: {detail}" if detail else "")
        )

    print("Started the game server; waiting for its health endpoint...")
    if wait_for_game_server():
        print(f"Game server is ready at {GAME_HOST}:{GAME_PORT}.")
        return container_name

    logs = run_docker(["logs", container_name]).stdout.strip()
    run_docker(["stop", container_name], timeout=15)
    detail = f"\nRecent server output:\n{logs[-2000:]}" if logs else ""
    raise RuntimeError(
        f"Game server did not become ready within {SERVER_START_TIMEOUT} seconds. "
        "Check the server output and confirm ports 8000, 45678, and 8001 are available."
        + detail
    )


def run_companion(open_browser: bool, owned_container: str | None) -> None:
    try:
        server = ThreadingHTTPServer((HOST, HTTP_PORT), Handler)
    except OSError as exc:
        raise RuntimeError(
            f"Could not start the viewer companion on {HOST}:{HTTP_PORT}. "
            "Stop the program using that port or set GEOMATES_VIEWER_PORT."
        ) from exc
    print(f"GeoMates viewer: http://{HOST}:{HTTP_PORT}/")
    print(f"Agent server: {GAME_HOST}:{GAME_PORT}")
    if open_browser:
        webbrowser.open(f"http://{HOST}:{HTTP_PORT}/")
    print("Press Ctrl+C to stop the viewer companion.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping agent sessions and closing the viewer.")
    finally:
        stop_all()
        server.server_close()
        if owned_container:
            result = run_docker(["stop", owned_container], timeout=15)
            if result.returncode != 0:
                print(f"Warning: could not stop game server container {owned_container}.", file=sys.stderr)
            else :
                print(f"Stopped game server container {owned_container}.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--launch",
        action="store_true",
        help="check/start the game server, wait until ready, then open the viewer",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="do not open a browser automatically (useful for remote development)",
    )
    args = parser.parse_args()

    if sys.version_info < (3, 10):
        print("Python 3.10 or newer is required.", file=sys.stderr)
        return 1

    owned_container = None
    try:
        if args.launch:
            owned_container = start_or_detect_game_server()
        run_companion(open_browser=args.launch and not args.no_browser, owned_container=owned_container)
    except (OSError, RuntimeError) as exc:
        print(f"GeoMates startup failed: {exc}", file=sys.stderr)
        if owned_container:
            try:
                run_docker(["stop", owned_container], timeout=15)
            except RuntimeError as stop_error:
                print(f"Could not stop the server container: {stop_error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
