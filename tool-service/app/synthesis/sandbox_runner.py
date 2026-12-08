"""Fixed sandbox runner. Executed as a separate process; never imported.

Protocol (must match sandbox.py):
  stdin  — JSON {module_path, cases, block_network, http_stub, fixtures,
            secrets, memory_mb, cpu_seconds}
  stderr — "@@case <id>" before each case
  stdout — one line "@@SANDBOX_RESULT@@<json>" with phase runner|import|cases
Standard library only: nothing from the service is on this path.
"""
import copy
import importlib.util
import io
import json
import sys
import traceback
import types

MARKER = "@@SANDBOX_RESULT@@"
_REAL_STDOUT = sys.stdout


def _apply_limits(memory_mb, cpu_seconds):
    try:
        import resource
    except ImportError:  # Windows: wall-clock timeout only
        return
    if memory_mb:
        limit = int(memory_mb) * 1024 * 1024
        try:
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass
    if cpu_seconds:
        secs = int(cpu_seconds)
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (secs, secs + 1))
        except (ValueError, OSError):
            pass
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    except (ValueError, OSError):
        pass


def _block_network():
    import socket

    def _refuse(*_a, **_k):
        raise OSError("network access is disabled in the sandbox for pure code")

    class _NoSocket:
        def __init__(self, *_a, **_k):
            _refuse()

    socket.socket = _NoSocket
    socket.create_connection = _refuse
    socket.getaddrinfo = _refuse


def _install_requests_stub(fixtures):
    fixtures = list(fixtures or [])
    state = {"i": 0}

    exc = types.ModuleType("requests.exceptions")

    class RequestException(IOError):
        def __init__(self, *args, response=None, request=None, **_k):
            super().__init__(*args)
            self.response = response
            self.request = request

    class ConnectionError(RequestException):  # noqa: A001
        pass

    class HTTPError(RequestException):
        pass

    class Timeout(RequestException):
        pass

    class ConnectTimeout(ConnectionError, Timeout):
        pass

    class ReadTimeout(Timeout):
        pass

    class TooManyRedirects(RequestException):
        pass

    class JSONDecodeError(RequestException, ValueError):
        pass

    for cls in (RequestException, ConnectionError, HTTPError, Timeout, ConnectTimeout,
                ReadTimeout, TooManyRedirects, JSONDecodeError):
        setattr(exc, cls.__name__, cls)

    class Response:
        def __init__(self, fixture, url, method):
            self.status_code = int(fixture.get("status", fixture.get("status_code", 200)))
            body = fixture.get("json", fixture.get("body"))
            self._json = body
            if isinstance(fixture.get("text"), str):
                self.text = fixture["text"]
            elif body is None:
                self.text = ""
            elif isinstance(body, str):
                self.text = body
            else:
                self.text = json.dumps(body)
            self.content = self.text.encode("utf-8")
            self.headers = dict(fixture.get("headers") or {"Content-Type": "application/json"})
            self.ok = 200 <= self.status_code < 400
            self.url = url
            self.reason = fixture.get("reason", "OK" if self.ok else "Error")
            self.method = method

        def json(self, **_k):
            if isinstance(self._json, (dict, list)):
                return copy.deepcopy(self._json)
            try:
                return json.loads(self.text)
            except ValueError as e:
                raise JSONDecodeError(str(e))

        def raise_for_status(self):
            if not self.ok:
                raise HTTPError(f"{self.status_code} {self.reason} for url: {self.url}", response=self)

    def request(method, url, *_a, **_k):
        method = str(method).upper()
        if not fixtures:
            raise ConnectionError(f"sandbox: no network — {method} {url} was not sent")
        fixture = fixtures[state["i"] % len(fixtures)]
        state["i"] += 1
        if fixture.get("raise"):
            kind = getattr(exc, str(fixture["raise"]), ConnectionError)
            raise kind(f"sandbox fixture raised {fixture['raise']} for {method} {url}")
        return Response(fixture, url, method)

    def _verb(m):
        return lambda url, *a, **k: request(m, url, *a, **k)

    class Session:
        def __init__(self):
            self.headers = {}
            self.auth = None
            self.params = {}

        def request(self, method, url, *a, **k):
            return request(method, url, *a, **k)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def close(self):
            pass

    for verb in ("get", "post", "put", "patch", "delete", "head", "options"):
        setattr(Session, verb, lambda self, url, *a, _v=verb.upper(), **k: request(_v, url, *a, **k))

    mod = types.ModuleType("requests")
    mod.exceptions = exc
    mod.Response = Response
    mod.Session = Session
    mod.session = Session
    mod.request = request
    for verb in ("get", "post", "put", "patch", "delete", "head", "options"):
        setattr(mod, verb, _verb(verb.upper()))
    for name in dir(exc):
        if not name.startswith("_"):
            setattr(mod, name, getattr(exc, name))
    sys.modules["requests"] = mod
    sys.modules["requests.exceptions"] = exc


def _emit(payload):
    _REAL_STDOUT.write(MARKER + json.dumps(payload, default=repr) + "\n")
    _REAL_STDOUT.flush()


def _serialisable(value):
    try:
        json.dumps(value)
        return True
    except (TypeError, ValueError):
        return False


def _call(run, kwargs):
    buf = io.StringIO()
    saved = sys.stdout
    sys.stdout = buf
    out = {}
    try:
        result = run(**copy.deepcopy(kwargs))
        out["raised"] = False
        out["serialisable"] = _serialisable(result)
        out["result"] = result if out["serialisable"] else repr(result)
    except BaseException as e:  # noqa: BLE001 — SystemExit included on purpose
        out["raised"] = True
        out["exception"] = f"{type(e).__name__}: {e}"
        out["traceback"] = traceback.format_exc()[-6000:]
    finally:
        sys.stdout = saved
    out["stdout"] = buf.getvalue()[-2000:]
    return out


def _main():
    payload = json.loads(sys.stdin.read() or "{}")
    _apply_limits(payload.get("memory_mb"), payload.get("cpu_seconds"))
    if payload.get("block_network"):
        _block_network()
    if payload.get("http_stub"):
        _install_requests_stub(payload.get("fixtures"))

    saved = sys.stdout
    sys.stdout = io.StringIO()
    try:
        spec = importlib.util.spec_from_file_location("candidate", payload["module_path"])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        run = getattr(module, "run", None)
        if not callable(run):
            raise AttributeError("the module defines no callable `run`")
    except BaseException as e:  # noqa: BLE001
        sys.stdout = saved
        _emit({
            "phase": "import",
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "traceback": traceback.format_exc()[-6000:],
        })
        return
    finally:
        sys.stdout = saved

    secrets = payload.get("secrets")
    results = []
    for case in payload.get("cases") or []:
        cid = str(case.get("id", len(results)))
        sys.stderr.write(f"@@case {cid}\n")
        sys.stderr.flush()
        kwargs = dict(case.get("input") or {})
        if secrets:
            kwargs["_secrets"] = dict(secrets)
        res = _call(run, kwargs)
        res["id"] = cid
        if case.get("repeat") and not res.get("raised"):
            again = _call(run, kwargs)
            first = json.dumps(res.get("result"), sort_keys=True, default=repr)
            second = json.dumps(again.get("result"), sort_keys=True, default=repr)
            res["repeat_equal"] = (not again.get("raised")) and first == second
            if not res["repeat_equal"]:
                res["repeat_detail"] = (
                    again.get("exception") if again.get("raised") else f"first={first[:300]} second={second[:300]}"
                )
        results.append(res)
    _emit({"phase": "cases", "ok": True, "results": results})


if __name__ == "__main__":
    try:
        _main()
    except BaseException as e:  # noqa: BLE001
        _emit({"phase": "runner", "ok": False, "error": f"{type(e).__name__}: {e}",
               "traceback": traceback.format_exc()[-6000:]})
