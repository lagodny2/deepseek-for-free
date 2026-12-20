import json
import mimetypes
import sys
import time
from pathlib import Path

from curl_cffi import requests, CurlMime

D = Path(__file__).resolve().parent
sys.path.insert(0, str(D))
from dsk.pow import DeepSeekPOW

CONFIG_PATH = D / "config.json"
if not CONFIG_PATH.exists():
    CONFIG_PATH.write_text(json.dumps({"token": "", "cookies": {}, "thinking": True,
                                      "search": False}, indent=2) + "\n", encoding="utf-8")
CFG = json.loads(CONFIG_PATH.read_text("utf-8"))
TOKEN = CFG["token"]
COOKIES = CFG["cookies"]
UA = CFG.get(
    "user_agent",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36",
)
BASE = "https://chat.deepseek.com/api/v0"
IMP = "chrome120"
HEADERS = {
    "authorization": "Bearer " + TOKEN,
    "origin": "https://chat.deepseek.com",
    "referer": "https://chat.deepseek.com/",
    "user-agent": UA,
    "x-client-platform": "web",
    "x-client-version": "2.7.0",
}
JSON_H = {"content-type": "application/json"}
DEBUG = False
_solver = None


class InvalidTokenError(RuntimeError):
    pass


class InvalidMessageIdError(RuntimeError):
    pass


class InvalidChatSessionError(RuntimeError):
    pass


class StreamStoppedError(RuntimeError):
    pass


class RateLimitError(StreamStoppedError):
    pass


def set_token(token):
    token = token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise ValueError("Токен не может быть пустым")
    HEADERS["authorization"] = "Bearer " + token


def save_token():
    path = D / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["token"] = HEADERS["authorization"][7:]
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    CFG["token"] = config["token"]


def set_debug(on):
    global DEBUG
    DEBUG = bool(on)


def _unwrap(r):
    try:
        data = r.json()
    except (ValueError, json.JSONDecodeError) as exc:
        body = r.text.strip()
        detail = body[:200] if body else "пустое тело ответа"
        content_type = r.headers.get("content-type", "не указан")
        raise RuntimeError("HTTP %s: %s (Content-Type: %s)" %
                           (r.status_code, detail, content_type)) from exc
    return _unwrap_data(data)


def _unwrap_data(data):
    if not isinstance(data, dict):
        raise RuntimeError("Сервер вернул неожиданный формат JSON")
    if DEBUG:
        print("[debug] API code=%s, msg=%s" % (data.get("code"), data.get("msg")))
    if data.get("code") == 40003:
        raise InvalidTokenError("API 40003: INVALID_TOKEN")
    if data.get("code") == 26:
        raise InvalidMessageIdError("API 26: invalid message id")
    if data.get("code") == 1 and str(data.get("msg", "")).strip().lower() == "invalid chat session id":
        raise InvalidChatSessionError("API 1: invalid chat session id")
    if data.get("code") != 0:
        raise RuntimeError("API %s: %s" % (data.get("code"), data.get("msg")))
    d = data.get("data") or {}
    if d.get("biz_code") == 40003:
        raise InvalidTokenError("API 40003: INVALID_TOKEN")
    if d.get("biz_code") == 26:
        raise InvalidMessageIdError("API 26: invalid message id")
    if d.get("biz_code") == 1 and str(d.get("biz_msg", "")).strip().lower() == "invalid chat session id":
        raise InvalidChatSessionError("API 1: invalid chat session id")
    if d.get("biz_code") not in (None, 0):
        raise RuntimeError("API %s: %s" % (d.get("biz_code"), d.get("biz_msg")))
    return d.get("biz_data", d)


def _get(path, params=None):
    r = requests.get(BASE + path, headers=HEADERS, cookies=COOKIES,
                     params=params, impersonate=IMP)
    return _unwrap(r)


def _post(path, payload):
    r = requests.post(BASE + path, headers={**HEADERS, **JSON_H},
                      cookies=COOKIES, json=payload, impersonate=IMP)
    return _unwrap(r)


def _pow(target="/api/v0/chat/completion"):
    global _solver
    if _solver is None:
        _solver = DeepSeekPOW()
    biz = _post("/chat/create_pow_challenge", {"target_path": target})
    return _solver.solve_challenge(biz["challenge"])


def create_session():
    biz = _post("/chat_session/create", {"agent": "chat"})
    return (biz.get("chat_session") or biz)["id"]


def list_sessions():
    biz = _get("/chat_session/fetch_page", {"lte_cursor.pinned": "false"})
    out = []
    for s in (biz or {}).get("chat_sessions") or []:
        out.append({
            "id": s.get("id"),
            "title": s.get("title") or "(без названия)",
            "updated": s.get("updated_at"),
        })
    return out


def get_history(sid):
    biz = _get("/chat/history_messages", {"chat_session_id": sid})
    out = []
    for m in (biz or {}).get("chat_messages") or []:
        role = str(m.get("role", "")).lower()
        text, think = "", ""
        frs = m.get("fragments")
        if frs:
            for f in frs:
                t = str(f.get("type", "")).upper()
                c = f.get("content") or ""
                if t == "THINK":
                    think += c
                elif t in ("REQUEST", "RESPONSE"):
                    text += c
        else:
            text = m.get("content") or ""
            think = m.get("thinking_content") or ""
        out.append({
            "id": m.get("message_id"),
            "role": "user" if role == "user" else "assistant",
            "text": text,
            "think": think,
        })
    return out


def last_id(hist):
    best = None
    for m in hist:
        mid = m.get("id")
        if mid is None:
            continue
        try:
            key = int(mid)
        except Exception:
            key = None
        if best is None or (key is not None and key >= best[0]):
            best = (key if key is not None else -1, mid)
    return best[1] if best else None


def last_completed_assistant_id(hist):
    """Use a saved assistant response, never an unfinished user message."""
    return last_id([m for m in hist if m.get("role") == "assistant"
                    and str(m.get("text") or "").strip()])


def recover_parent(ch):
    if not ch.sid:
        return False
    previous = ch.parent
    parent = last_completed_assistant_id(get_history(ch.sid))
    if parent is None:
        return False
    ch.parent = parent
    return parent != previous


def delete_session(sid):
    _post("/chat_session/delete", {"chat_session_id": sid})


def rename_session(sid, title):
    _post("/chat_session/update_title",
          {"chat_session_id": sid, "title": title})


def _file_status(fid):
    try:
        biz = _get("/file/fetch_files", {"file_ids": fid})
        files = (biz or {}).get("files") or []
        return str((files[0] if files else {}).get("status", "")).upper()
    except Exception:
        return ""


def upload_file(path):
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError("Файл не найден: %s" % p)
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    mp = CurlMime()
    try:
        mp.addpart(name="file", content_type=ctype,
                   filename=p.name, local_path=str(p))
        r = requests.post(BASE + "/file/upload", headers=HEADERS,
                          cookies=COOKIES, multipart=mp, impersonate=IMP)
        biz = _unwrap(r) or {}
    finally:
        try:
            mp.close()
        except Exception:
            pass
    fid = (biz.get("id") or (biz.get("file") or {}).get("id")
           or ((biz.get("files") or [{}])[0]).get("id"))
    if not fid:
        raise RuntimeError("Сервер не вернул ID файла: %s" % str(biz)[:200])
    for _ in range(25):
        st = _file_status(fid)
        if st in ("", "SUCCESS"):
            break
        if st in ("FAILED", "UNSUPPORTED", "CONTENT_EMPTY", "ERROR"):
            raise RuntimeError("Файл отклонён: " + st)
        time.sleep(1)
    return fid


class Chat:
    def __init__(self, sid=None, parent=None, started=False):
        self.sid = sid
        self.parent = parent
        self.started = started
        self._kind = "answer"
        self._path = None

    def _frag(self, f):
        t = str(f.get("type", "RESPONSE")).upper()
        self._kind = "think" if t == "THINK" else "answer"
        c = f.get("content")
        return [(self._kind, c)] if c else []

    def _handle(self, p, v):
        out = []
        if p is not None:
            self._path = p
        if isinstance(v, dict):
            resp = v.get("response", v)
            if isinstance(resp, dict):
                if resp.get("message_id") is not None:
                    self.parent = resp["message_id"]
                for f in resp.get("fragments") or []:
                    if isinstance(f, dict):
                        out += self._frag(f)
        elif isinstance(v, list):
            if v and all(isinstance(x, dict) and "p" in x for x in v):
                for x in v:
                    out += self._handle(x.get("p"), x.get("v"))
            else:
                for f in v:
                    if isinstance(f, dict) and ("content" in f or "type" in f):
                        out += self._frag(f)
        elif isinstance(v, str):
            path = self._path
            if path is None or "content" in path:
                kind = "think" if (path and "thinking" in path) else self._kind
                out.append((kind, v))
        return out

    def stream(self, prompt, thinking=True, search=False, files=None):
        if not self.sid:
            self.sid = create_session()
            self.parent = None
        files = files or []
        headers = {**HEADERS, **JSON_H,
                   "accept": "text/event-stream",
                   "x-ds-pow-response": _pow()}
        payload = {
            "chat_session_id": self.sid,
            "parent_message_id": self.parent,
            "prompt": prompt,
            "ref_file_ids": files,
            "thinking_enabled": bool(thinking),
            "search_enabled": bool(search) and not files,
        }
        r = requests.post(BASE + "/chat/completion", headers=headers,
                          cookies=COOKIES, json=payload, stream=True,
                          impersonate=IMP)
        if r.status_code != 200:
            raise RuntimeError("HTTP %s: %s" % (r.status_code, r.text[:300]))
        content_type = r.headers.get("content-type", "").lower()
        if DEBUG:
            print("[debug] completion HTTP %s, content-type: %s" %
                  (r.status_code, content_type or "не указан"))
        if "application/json" in content_type:
            raw = b"".join(chunk if isinstance(chunk, bytes) else chunk.encode("utf-8")
                           for chunk in r.iter_content() if chunk)
            if not raw:
                raise RuntimeError("Сервер вернул пустой JSON-ответ (HTTP 200)")
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeDecodeError) as exc:
                raise RuntimeError("Сервер вернул некорректный JSON (HTTP 200)") from exc
            _unwrap_data(data)
            raise RuntimeError("Сервер вернул JSON вместо потока сообщений (HTTP 200)")
        self._kind, self._path = "answer", None
        line_count = event_count = parsed_count = yielded_count = 0
        shapes = []
        for raw in r.iter_lines():
            if not raw:
                continue
            line_count += 1
            line = (raw.decode("utf-8", errors="replace")
                    if isinstance(raw, bytes) else raw).strip()
            if not line.startswith("data:"):
                continue
            event_count += 1
            s = line[5:].strip()
            if not s or s == "[DONE]":
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            parsed_count += 1
            if "finish_reason" in obj and "clear_response" in obj:
                message = obj.get("content")
                reason = obj.get("finish_reason")
                detail = message.strip() if isinstance(message, str) else ""
                if not detail:
                    detail = "причина: %s" % (reason or "не указана")
                if "messages too frequent" in detail.lower():
                    raise RateLimitError(detail)
                raise StreamStoppedError("Сервер остановил ответ: " + detail)
            if DEBUG and len(shapes) < 8:
                value = obj.get("v")
                shapes.append({"keys": sorted(obj.keys()), "path": obj.get("p"),
                               "value_type": type(value).__name__,
                               "value_keys": sorted(value.keys()) if isinstance(value, dict) else []})
            if obj.get("response_message_id") is not None:
                self.parent = obj["response_message_id"]
            for item in self._handle(obj.get("p"), obj.get("v")):
                yielded_count += 1
                yield item
        if DEBUG:
            print("[debug] поток: строк=%d, событий=%d, JSON=%d, фрагментов=%d" %
                  (line_count, event_count, parsed_count, yielded_count))
            for shape in shapes:
                print("[debug] формат:", shape)
