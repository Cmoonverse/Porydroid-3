"""Cliente Python del servidor PoryBattle-ROM (server.js). Misma forma que el conductor (driver.js), en snake_case.

    with RomBattleClient(rom="PkmnTeamRocket.gba", sim="kit/simulador-tre/") as b:
        b.start(player_specs, enemy_specs, "normal", idle_frames=0)
        res = b.apply({"kind": "move", "slot": 0})
        # dobles:
        b.start(player, enemy, "normal", 0, double=True)
        res = b.apply_turn([{"kind": "move", "slot": 0, "target": 1}, {"kind": "move", "slot": 0, "target": 1}])

Un cliente = un proceso Node = un combate. Si una llamada vence el tiempo límite el proceso se mata (no se sabe en
qué punto del emulador quedó) y el cliente queda cerrado: crea otro. Un rechazo del conductor NO mata el proceso.

El parámetro `clock` se acepta e ignora por compatibilidad con código antiguo: el conductor (≥1.1) congela el
reloj por su cuenta y el combate es reproducible entre procesos sin fijar la hora desde Python.
"""
import atexit
import collections
import json
import os
import queue
import subprocess
import threading
import weakref
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SERVER = HERE / "server.js"
DEFAULT_TIMEOUT = 60.0     # un apply normal tarda ~1-2 s; ver INFORME.md


class RomError(Exception):
    """Error devuelto por el conductor (tipo 'Error': p. ej. acción no legal)."""
    def __init__(self, message, type_="Error", ctx=None):
        super().__init__(message)
        self.type, self.ctx = type_, ctx or {}


class UnsupportedAction(RomError):
    """El conductor rechaza la acción por no estar implementada (p. ej. objetos de combate)."""


class ProtocolError(RomError):
    """Petición mal formada, método desconocido o llamada antes de init (no viene del emulador)."""


class RomTimeout(RomError):
    """La llamada superó el tiempo límite; el proceso fue terminado."""


class RomProcessDied(RomError):
    """El proceso Node terminó o cerró su salida antes de responder."""


_LIVE = weakref.WeakSet()


def _kill_all():
    for c in list(_LIVE):
        try:
            c._kill()
        except Exception:
            pass


atexit.register(_kill_all)


def _to_exc(err):
    t, msg, ctx = err.get("type", "Error"), err.get("message", ""), err.get("ctx")
    cls = {"UnsupportedAction": UnsupportedAction, "ProtocolError": ProtocolError}.get(t, RomError)
    return cls(msg, t, ctx)


class RomBattleClient:
    def __init__(self, rom=None, sim=None, fake=False, node="node", server=None, driver=None, timeout=DEFAULT_TIMEOUT,
                 env=None, init_timeout=None, clock=None):
        self.rom, self.sim, self.fake, self.timeout = rom, sim, fake, timeout
        self._closed = False
        # clock se acepta e ignora (compatibilidad). El determinismo lo garantiza el conductor ≥1.1.
        self.clock = clock
        self.init_timeout = init_timeout if init_timeout is not None else max(timeout, 120.0)
        cmd = [node, str(server or DEFAULT_SERVER)]
        if fake:
            cmd.append("--fake")
        if driver:
            cmd += ["--driver", str(driver)]
        e = dict(os.environ)
        e.update(env or {})
        try:
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e,
                                          text=True, encoding="utf-8", bufsize=1)
        except FileNotFoundError as ex:
            self._closed = True
            raise RomProcessDied(f"no se pudo lanzar Node ({node!r}): {ex}", "ProcessDied")
        self.pid = self._proc.pid
        self._lines = queue.Queue()
        self._stderr = collections.deque(maxlen=60)
        self._next_id = 0
        self._lock = threading.Lock()
        self._threads = [threading.Thread(target=self._read_out, daemon=True), threading.Thread(target=self._read_err, daemon=True)]
        for t in self._threads:
            t.start()
        _LIVE.add(self)
        self.info = None
        self._init_done = False

    def _read_out(self):
        try:
            for line in self._proc.stdout:
                self._lines.put(line)
        finally:
            self._lines.put(None)

    def _read_err(self):
        try:
            for line in self._proc.stderr:
                self._stderr.append(line.rstrip())
        except Exception:
            pass

    def stderr_tail(self):
        return "\n".join(self._stderr)

    def _kill(self):
        p = self._proc
        if p.poll() is None:
            p.kill()
        try:
            p.wait(timeout=5)
        except Exception:
            pass

    def _finish(self):
        self._closed = True
        self._kill()
        for s in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
            try:
                s.close()
            except Exception:
                pass
        for t in self._threads:
            t.join(timeout=2)
        _LIVE.discard(self)

    @property
    def alive(self):
        return not self._closed and self._proc.poll() is None

    def __enter__(self):
        try:
            self.init()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def __del__(self):
        try:
            if getattr(self, "_proc", None) is not None and not self._closed:
                self._kill()
        except Exception:
            pass

    def call(self, method, params=None, timeout=None):
        with self._lock:
            if self._closed:
                raise RomProcessDied("el cliente está cerrado (por close, un fallo o un tiempo límite)")
            self._next_id += 1
            rid = self._next_id
            try:
                self._proc.stdin.write(json.dumps({"id": rid, "method": method, "params": params or {}}, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                self._finish()
                raise RomProcessDied("no se pudo escribir al proceso Node (¿murió?). stderr: " + self.stderr_tail())
            limit = self.timeout if timeout is None else timeout
            while True:
                try:
                    line = self._lines.get(timeout=limit)
                except queue.Empty:
                    self._finish()
                    raise RomTimeout(f"'{method}' superó {limit} s; proceso Node terminado. stderr: {self.stderr_tail()}", "Timeout")
                if line is None:
                    rc = self._proc.poll()
                    self._finish()
                    raise RomProcessDied(f"el proceso Node terminó (código {self._proc.returncode if rc is None else rc}) sin responder a '{method}'. stderr: {self.stderr_tail()}", "ProcessDied")
                try:
                    msg = json.loads(line)
                except ValueError:
                    self._finish()
                    raise ProtocolError("el servidor emitió una línea que no es JSON: " + line[:200], "ProtocolError")
                if msg.get("id") != rid:
                    continue
                if msg.get("ok"):
                    return msg.get("result")
                raise _to_exc(msg.get("error") or {})

    def init(self):
        if self._init_done:
            return self.info
        # clock se envía por compatibilidad pero el servidor lo ignora
        self.info = self.call("init", {"rom": self.rom, "sim": self.sim, "clock": self.clock}, timeout=self.init_timeout)
        self._init_done = True
        return self.info

    def start(self, player, enemy, difficulty="normal", idle_frames=0, double=False):
        self.init()
        return self.call("start", {"player": player, "enemy": enemy, "difficulty": difficulty,
                                   "idleFrames": idle_frames, "double": double})["phase"]

    def state(self):
        return self.call("state")

    def framebuffer(self):
        return self.call("framebuffer")

    def set_keys(self, mask):
        return self.call("set_keys", {"mask": int(mask)})

    def run_frames(self, frames=2):
        return self.call("run_frames", {"frames": int(frames)})

    def phase(self):
        return self.state()["phase"]

    def legal_actions(self):
        return self.call("legal_actions")

    def unsupported_actions(self):
        return self.call("unsupported_actions")

    def apply(self, action, timeout=None):
        return self.call("apply", {"action": action}, timeout=timeout)

    def apply_turn(self, actions, timeout=None):
        """Dobles: una acción por Pokémon que elige; devuelve el resultado de la última (resolved=True si el turno se ejecutó)."""
        return self.call("apply_turn", {"actions": actions}, timeout=timeout)

    def log(self):
        """Log del driver. Reproducible entre procesos gracias al reloj congelado del conductor (≥1.1)."""
        return self.call("log")

    def replay(self, log, timeout=None):
        # Se ignora un eventual campo `clock` residual de logs antiguos
        lg = {k: v for k, v in log.items() if k != "clock"}
        return self.call("replay", {"log": lg}, timeout=timeout)

    def ping(self):
        return self.call("ping")

    def close(self):
        """Cierre limpio e idempotente: pide 'close', espera 5 s y, si no sale, mata el proceso."""
        if self._closed:
            return
        try:
            if self._init_done or self._proc.poll() is None:
                self._proc.stdin.write(json.dumps({"id": 0, "method": "close"}) + "\n")
                self._proc.stdin.flush()
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        except (BrokenPipeError, OSError, ValueError):
            pass
        self._finish()
