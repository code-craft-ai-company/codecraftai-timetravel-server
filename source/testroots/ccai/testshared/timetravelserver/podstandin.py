"""
    .. module:: ccai.testshared.timetravelserver.podstandin
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: A 127.0.0.1 stand-in for the pod's RemoteControlServer (pod spec F5.1, decision
               D18/D28), mirroring codecraftai-timetravel-pod 1.4.0 ``remote/server.py``.
"""

import json
import socket
import threading


POD_TOKEN = "pod-instance-credential"
GLOBAL_TOKEN = "server-wide-token"

CONFIGURATION_FIELDS = ("trace_calls", "trace_lines", "trace_variables", "record_inner_portals")


class PodProtocolStandIn:
    """
        A 127.0.0.1 listener that replies the way the pod's RemoteControlServer does.
    """

    def __init__(self, token: str = POD_TOKEN):
        self.token = token
        self.requests = []
        self.portals = {"core.user_login": False}
        self.configuration = {"trace_calls": True, "trace_lines": False, "trace_variables": False,
                              "record_inner_portals": False}
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.2)
        self.address = "127.0.0.1:{}".format(self._sock.getsockname()[1])
        self._running = True
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return

    def _reply(self, request: dict) -> dict:
        if request.get("token") != self.token:
            return {"status": "error", "message": "Authentication failed"}
        command = request.get("command")
        params = request.get("params") or {}
        if command == "list_portals":
            items = [{"name": name, "active": active, "expression": None, "once": False,
                      "capture_id": None, "session_id": None}
                     for name, active in self.portals.items()]
            return {"status": "ok", "data": {"portals": items}}
        if command in ("activate_portal", "deactivate_portal"):
            name = params.get("name")
            if name is None:
                return {"status": "error", "message": "Missing 'name' parameter"}
            self.portals[name] = command == "activate_portal"
            key = "activated" if command == "activate_portal" else "deactivated"
            return {"status": "ok", "data": {key: name}}
        if command == "get_configuration":
            return {"status": "ok", "data": {"configuration": dict(self.configuration)}}
        if command == "update_configuration":
            unknown = sorted(key for key in params if key not in CONFIGURATION_FIELDS)
            if unknown:
                return {"status": "error", "message": "Unknown configuration field(s): {}".format(", ".join(unknown))}
            self.configuration.update(params)
            return {"status": "ok", "data": {"configuration": dict(self.configuration)}}
        return {"status": "error", "message": "Unknown command: {}".format(command)}

    def _serve(self):
        while self._running:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                if not data:
                    continue
                request = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
                self.requests.append(request)
                conn.sendall(json.dumps(self._reply(request)).encode("utf-8") + b"\n")
        return

    def close(self):
        self._running = False
        self._sock.close()
        self._thread.join(timeout=2.0)
        return
