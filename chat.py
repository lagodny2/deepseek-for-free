from datetime import datetime
from pathlib import Path
import time
import re
import subprocess
import json

import my_client as api
from my_client import CFG, Chat
from chat_archive import ChatArchive
from tools import Workspace, describe, execute, has_incomplete_tool, parse_tools, tools_prompt

D = Path(__file__).resolve().parent
SYSF = D / "system.txt"
SYSF.touch(exist_ok=True)

# Inicjalizacja środowiska roboczego w bieżącym katalogu
WORKSPACE_DIR = D / "workspace"
WORKSPACE_DIR.mkdir(exist_ok=True)
ws = Workspace(WORKSPACE_DIR)
ARCHIVE_DIR = WORKSPACE_DIR / "история_чатов"


def archive_action(action, *args, **kwargs):
  try:
    return action(*args, **kwargs)
  except (OSError, ValueError, TypeError) as e:
    print("Не удалось сохранить локальную историю:", e)
    return None

S = {
    "think": bool(CFG.get("thinking", True)),
    "search": bool(CFG.get("search", False)),
    "show": True,
    "agent": True,  # Automatyczne wykonywanie narzędzi
  "agent_delay": 5,
}
GREY, RST = "\033[90m", "\033[0m"
FILE_LINKS = []


def notify(error=False):
  """Play a system sound without interrupting the chat if audio fails."""
  try:
    import winsound
    sound = D / "completion.wav"
    if not error and sound.is_file():
      winsound.PlaySound(str(sound), winsound.SND_FILENAME | winsound.SND_ASYNC)
    else:
      winsound.MessageBeep(winsound.MB_ICONHAND if error else winsound.MB_OK)
  except (ImportError, OSError, RuntimeError):
    print("\a", end="", flush=True)


def timestamp():
  print(f"[{datetime.now():%H:%M:%S}]")


def wait_for_retry(seconds):
  deadline = time.monotonic() + seconds
  while True:
    remaining = max(0, int(deadline - time.monotonic() + 0.999))
    print(f"\rОжидание повтора: {remaining:2d} сек.  ", end="", flush=True)
    if not remaining:
      break
    time.sleep(min(1, max(0, deadline - time.monotonic())))
  print()


class MarkdownDisplay:
  """Format complete streamed lines while preserving the original response."""
  def __init__(self):
    self.pending = ""
    self.in_code = False

  def _line(self, line):
    if line.lstrip().startswith("```"):
      self.in_code = not self.in_code
      return
    # Existing absolute Windows paths get a numbered Explorer shortcut.
    paths = re.findall(r'(?<![\w/])([A-Za-z]:[\\/][^`"\r\n<>|*?]+)', line)
    for candidate in paths:
      candidate = candidate.strip().rstrip('.,;:!')
      path = Path(candidate)
      if path.is_file() and str(path) not in FILE_LINKS:
        FILE_LINKS.append(str(path))
      if path.is_file():
        line += "  [файл %d: /open %d]" % (FILE_LINKS.index(str(path)) + 1,
                                          FILE_LINKS.index(str(path)) + 1)
    if not self.in_code:
      def link(label, url):
        return "\033]8;;" + url + "\033\\" + label + "\033]8;;\033\\"

      # Use placeholders so later formatting cannot alter hyperlink targets.
      links = []
      def store_link(match):
        label, url = match.group(1), match.group(2)
        links.append(link(label, url))
        return "\x00LINK%d\x00" % (len(links) - 1)

      line = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", store_link, line)
      line = re.sub(r"\*\*(.+?)\*\*", lambda m: "\033[1m" + m[1] + "\033[22m", line)
      line = re.sub(r"`([^`]+)`", lambda m: "\033[36m" + m[1] + "\033[39m", line)
      line = re.sub(r"^(#{1,6})\s+(.+)", lambda m: "\033[1m" + m[2] + "\033[22m", line)
      def plain_link(match):
        url = match.group(0)
        trimmed = url.rstrip(".,;:!?)")
        return link(trimmed, trimmed) + url[len(trimmed):]
      line = re.sub(r"https?://[^\s<>\x00-\x1f]+", plain_link, line)
      for i, value in enumerate(links):
        line = line.replace("\x00LINK%d\x00" % i, value)
    print(line, end="\n", flush=True)

  def write(self, text):
    self.pending += text
    while "\n" in self.pending:
      line, self.pending = self.pending.split("\n", 1)
      self._line(line)

  def flush(self):
    if self.pending:
      self._line(self.pending)
      self.pending = ""


HELP = """Команды чата:
/menu           вернуться к списку чатов
/new            новый чат
/hist [n]       последние n сообщений (по умолчанию 6)
/img путь       прикрепить изображение к следующему сообщению
/file путь      прикрепить файл
/multi          многострочный ввод, завершить строкой /end
/agent on|off   режим агента
/think on|off   мышление модели
/show on|off    показывать ход мыслей
/search on|off  поиск в интернете
/save [файл]    сохранить последний ответ
/open номер     открыть папку и выделить файл из ответа
/sys [текст]    показать или задать системную инструкцию
/rename название  переименовать чат
/del            удалить чат
/debug on|off   показывать ответы сервера
/token          обновить токен без перезапуска
/exit           выход"""


def fmt_time(ts):
  try:
    return datetime.fromtimestamp(float(ts)).strftime("%d.%m %H:%M")
  except Exception:
    return ""


def onoff(arg, cur):
  a = arg.lower()
  if a in ("on", "1", "tak", "t", "да", "д"):
    return True
  if a in ("off", "0", "nie", "n", "нет", "н"):
    return False
  return not cur


def renew_token():
  print("Токен сессии DeepSeek недействителен. Войдите на chat.deepseek.com")
  print("и введите новый токен. Enter без токена отменяет операцию.")
  old_auth = api.HEADERS.get("authorization", "")
  try:
    token = input("Новый токен (будет виден): ")
    if not token.strip():
      return False
    api.set_token(token)
    api.list_sessions()
    api.save_token()
    print("Токен проверен и сохранён.")
    return True
  except (EOFError, KeyboardInterrupt):
    print("\nОбновление токена отменено.")
    return False
  except Exception as e:
    print("Не удалось проверить токен:", e)
    timestamp()
    return False
  finally:
    if api.HEADERS.get("authorization") != "Bearer " + api.CFG.get("token", ""):
      api.HEADERS["authorization"] = old_auth


def show_hist(hist, n=6):
  if not hist:
    print("(пусто)")
    return
  for m in hist[-n:]:
    who = "Вы" if m["role"] == "user" else "AI"
    t = m["text"].strip()
    if len(t) > 700:
      t = t[:700] + " […]"
    print("\n[%s] " % who, end="")
    if m["role"] == "user":
      print(t)
    else:
      display = MarkdownDisplay()
      display.write(t)
      display.flush()


def open_chat(s):
  ch = Chat(sid=s["id"], started=True)
  try:
    hist = api.get_history(s["id"])
  except api.InvalidTokenError:
    if renew_token():
      try:
        hist = api.get_history(s["id"])
      except Exception as e:
        print("Не удалось загрузить историю:", e)
        timestamp()
        return None
    else:
      return None
  except Exception as e:
    print("Не удалось загрузить историю:", e)
    timestamp()
    notify(error=True)
    return None
  ch.parent = api.last_id(hist)
  ch.archive = archive_action(ChatArchive, ARCHIVE_DIR, s["title"], s["id"], hist)
  if ch.archive and ch.archive.path and s["title"] != "(без названия)" and ch.archive.data['title'] != s['title']:
    archive_action(ch.archive.set_title, s["title"])
  show_hist(hist, 4)
  if hist and ch.parent is None:
    print(
        "\nВнимание: нет ID последнего сообщения, продолжение может создать новую"
        " ветку. Попробуйте /debug on."
    )
  print("\nОткрыт чат:", s["title"])
  return ch


def open_local_archive(sessions):
  if not ARCHIVE_DIR.is_dir():
    print("Локальных копий пока нет.")
    return None
  archives = []
  for path in sorted(ARCHIVE_DIR.glob("*.json"), key=lambda p: p.name.casefold()):
    try:
      data = json.loads(path.read_text(encoding="utf-8"))
      if isinstance(data, dict) and isinstance(data.get("messages"), list):
        archives.append((path, data))
    except (OSError, ValueError):
      continue
  if not archives:
    print("Локальных копий пока нет.")
    return None
  print("\n=== Локальные копии ===")
  for i, (path, data) in enumerate(archives, 1):
    print("%d. %s" % (i, data.get("title") or path.stem))
  try:
    choice = input("Номер = открыть | Enter = назад > ").strip()
  except (EOFError, KeyboardInterrupt):
    return None
  if not choice.isdigit() or not 1 <= int(choice) <= len(archives):
    return None
  _, data = archives[int(choice) - 1]
  print("\n=== %s ===" % (data.get("title") or "Чат"))
  for message in data["messages"]:
    if not isinstance(message, dict):
      continue
    role = {"user": "Вы", "assistant": "AI", "tool": "Инструмент"}.get(message.get("role"), "Сообщение")
    print("\n[%s]" % role)
    display = MarkdownDisplay()
    display.write(str(message.get("text") or ""))
    display.flush()
  sid = data.get("session_id")
  session = next((s for s in sessions if sid and s.get("id") == sid), None)
  if not session:
    print("\nЧат не найден в доступном списке текущего аккаунта. Локальная копия открыта для чтения.")
    return None
  try:
    choice = input("\nПродолжить этот чат в DeepSeek? (д/н) > ").strip().lower()
  except (EOFError, KeyboardInterrupt):
    return None
  if choice in ("д", "да", "y", "yes"):
    return open_chat(session)
  return None


def menu():
  while True:
    if not api.CFG.get("token", "").strip():
      if not renew_token():
        return None
    try:
      sessions = api.list_sessions()
    except api.InvalidTokenError:
      notify(error=True)
      print("Токен сессии DeepSeek истёк или недействителен.")
      timestamp()
      print("Войдите на chat.deepseek.com и введите актуальный токен аккаунта.")
      try:
        token = input("Токен (виден при вводе; Enter = выход): ")
        if not token.strip():
          return None
        api.set_token(token)
        sessions = api.list_sessions()
        api.save_token()
        print("Токен проверен и сохранён в config.json.")
      except (EOFError, KeyboardInterrupt):
        return None
      except Exception as e:
        print("Не удалось проверить токен:", e)
        timestamp()
        notify(error=True)
        continue
    except Exception as e:
      print("Не удалось загрузить список чатов:", e)
      timestamp()
      notify(error=True)
      sessions = []
    print("\n=== Ваши чаты ===")
    visible_sessions = sessions[:30]
    for i, s in enumerate(visible_sessions, 1):
      print("%2d. %s  %s" % (i, s["title"][:45], fmt_time(s["updated"])))
    if not sessions:
      print("(нет чатов или произошла ошибка)")
    try:
      c = (
          input(
              "\nНомер = открыть | l = локальные копии | n = новый | r = обновить | q = выход > "
          )
          .strip()
          .lower()
      )
    except (EOFError, KeyboardInterrupt):
      return None
    if c == "q":
      return None
    if c == "r":
      continue
    if c == "n":
      print("Новый чат (создастся после первого сообщения).")
      return Chat()
    if c == "l":
      ch = open_local_archive(sessions)
      if ch is not None:
        return ch
      continue
    if c.isdigit() and 1 <= int(c) <= len(visible_sessions):
      ch = open_chat(visible_sessions[int(c) - 1])
      if ch is not None:
        return ch
      continue
    print("Неизвестная команда.")


def talk(ch, prompt, files):
  ans, mode = "", None
  display = MarkdownDisplay()
  try:
    for kind, txt in ch.stream(prompt, S["think"], S["search"], files):
      if kind != mode:
        if mode == "answer":
          display.flush()
        if mode == "think" and S["show"]:
          print(RST + "\n")
        elif mode == "think":
          print()
        if kind == "think":
          if S["show"]:
            print(GREY + "[мышление] ", end="", flush=True)
          else:
            print("[думаю…]", end="", flush=True)
        mode = kind
      if kind == "think":
        if S["show"]:
          print(txt, end="", flush=True)
      else:
        ans += txt
        display.write(txt)
  except KeyboardInterrupt:
    display.flush()
    print(RST + "\n[прервано]")
    timestamp()
    return ans or None
  except api.InvalidMessageIdError:
    display.flush()
    raise
  except api.InvalidTokenError:
    display.flush()
    raise
  except api.InvalidChatSessionError:
    display.flush()
    raise
  except api.StreamStoppedError:
    display.flush()
    raise
  except Exception as e:
    display.flush()
    print(RST + "\nОшибка:", e)
    timestamp()
    return ans or None
  display.flush()
  print(RST)
  if not ans.strip():
    print("(пустой ответ, попробуйте /debug on)")
    timestamp()
    return None
  timestamp()
  return ans


def run_agent_loop(ch, initial_prompt, pending_files):
  """Pętla wykonująca narzędzia, dopóki AI o nie prosi."""
  prompt = initial_prompt
  files = pending_files
  format_retries = 0
  empty_retries = 0
  continuing = False
  id_recovered = False
  rate_retries = 0
  auth_retried = False

  while True:
    try:
      ans = talk(ch, prompt, files)
    except api.InvalidChatSessionError:
      archive = getattr(ch, "archive", None)
      print("\nЧат недоступен в текущем аккаунте. Повторные запросы остановлены.")
      if archive:
        try:
          archive.bind(ch.sid)
          archive.save()
          print("Локальная история сохранена:", archive.path)
        except (OSError, ValueError, TypeError) as e:
          print("Локальную историю сохранить не удалось:", e)
      else:
        print("Локальная история недоступна.")
      timestamp()
      return None
    except api.InvalidTokenError:
      notify(error=True)
      if not auth_retried and renew_token():
        auth_retried = True
        print("Повторяю запрос с новым токеном.")
        continue
      return None
    except api.RateLimitError as e:
      delays = (10, 15, 20, 25, 30)
      if rate_retries >= len(delays):
        print("\nСервер всё ещё ограничивает частоту запросов:", e)
        timestamp()
        return None
      delay = delays[rate_retries]
      rate_retries += 1
      print(f"\nСлишком много запросов. Повтор через {delay} сек. "
            f"({rate_retries}/{len(delays)}; Ctrl+C — отмена)")
      timestamp()
      try:
        wait_for_retry(delay)
      except KeyboardInterrupt:
        print("\nОжидание отменено.")
        timestamp()
        return None
      try:
        api.recover_parent(ch)
      except Exception as history_error:
        print("Не удалось обновить историю:", history_error)
        timestamp()
      continue
    except api.StreamStoppedError as e:
      print("\n", e, sep="")
      timestamp()
      return None
    except api.InvalidMessageIdError as e:
      try:
        recovered = not id_recovered and api.recover_parent(ch)
      except Exception as history_error:
        recovered = False
        print("Не удалось обновить историю:", history_error)
        timestamp()
      if recovered:
        id_recovered = True
        print(f"{GREY}[Связь с последним ответом восстановлена. Повтор...]{RST}")
        continue
      print("Ошибка:", e, "— не удалось восстановить историю чата.")
      timestamp()
      return None
    files = []  # pliki wysyłamy tylko w pierwszej wiadomości turze
    archive = getattr(ch, "archive", None)
    if archive:
      archive_action(archive.bind, ch.sid)
    if not ans:
      if continuing and empty_retries < 2:
        empty_retries += 1
        try:
          if api.recover_parent(ch):
            print(f"{GREY}[Связь с последним ответом восстановлена.]{RST}")
        except Exception as e:
          print(f"{GREY}[Не удалось обновить историю: {e}]{RST}")
          timestamp()
        print(f"{GREY}[Пустой ответ. Повтор продолжения {empty_retries}/2...]{RST}")
        continue
      return None
    empty_retries = 0
    rate_retries = 0
    if archive:
      archive_action(archive.append, "assistant", ans)

    # Sprawdź, czy AI wywołało jakieś narzędzia
    calls = parse_tools(ans)
    if not S["agent"]:
      return ans
    if not calls and has_incomplete_tool(ans) and format_retries < 2:
      format_retries += 1
      prompt = ("Блок инструмента сформирован неверно и не был выполнен. "
                "Повтори вызов целиком с закрывающим тегом [[/TOOL]].")
      print(f"\n{GREY}[Агент исправляет формат вызова инструмента...]{RST}")
      continue
    if not calls:
      return ans  # Brak narzędzi lub выключен tryb agenta -> koniec tury
    format_retries = 0

    feedback_parts = []
    for c in calls:
      print(f"\n{GREY}[Агент -> инструмент] {describe(c)}{RST}")
      res, img_path = execute(ws, c)
      if archive:
        archive_action(archive.append, "tool", res, name=c['name'])
      print(f"{GREY}[Результат инструмента]\n{_trunc_out(res)}{RST}")
      timestamp()
      if res.startswith("ОШИБКА:"):
        notify(error=True)
      feedback_parts.append(f"Результат выполнения инструмента {c['name']}:\n{res}")

      # Jeśli narzędzie zrobiło screenshot, dołączamy go automatycznie do następnego zapytania
      if img_path and img_path.is_file():
        try:
          fid = api.upload_file(str(img_path))
          files.append(fid)
          print(f"{GREY}[Агент] Снимок экрана прикреплён к следующему шагу.{RST}")
        except Exception as e:
          print(f"Ошибка загрузки снимка: {e}")
          timestamp()
          notify(error=True)

    # Przygotowujemy odpowiedź zwrotną dla modelu z wynikami narzędzi
    prompt = (
        "Результаты выполнения инструментов:\n"
        + "\n\n".join(feedback_parts)
        + "\nПроанализируй результаты. Если задача не завершена, используй другие"
        " инструменты или напиши итог."
    )
    continuing = True
    delay = S["agent_delay"]
    print(f"\n{GREY}[Агент продолжит через {delay} сек.]{RST}")
    try:
      wait_for_retry(delay)
    except KeyboardInterrupt:
      print("\nРабота агента остановлена.")
      timestamp()
      return None


def _trunc_out(text):
  if len(text) <= 1500:
    return text
  return text[:500] + "\n[... сокращено ...]\n" + text[-800:]


def run_chat(ch):
  pending = []
  last = ""
  print(HELP)
  print(
      f"Рабочая папка агента: {ws.root} (все файлы создаются в папке"
      " workspace/)"
  )
  while True:
    try:
      u = input("\nВы> ").strip()
    except (EOFError, KeyboardInterrupt):
      return False
    if not u:
      continue
    msg = u
    if u.startswith("/"):
      msg = None
      cmd, _, arg = u.partition(" ")
      arg = arg.strip()
      try:
        if cmd == "/exit":
          return False
        elif cmd in ("/menu", "/list"):
          return True
        elif cmd == "/help":
          print(HELP)
        elif cmd == "/new":
          ch, pending, last = Chat(), [], ""
          print("Новый чат (создастся после первого сообщения).")
        elif cmd == "/hist":
          if not ch.sid:
            print("(пусто)")
          else:
            n = int(arg) if arg.isdigit() else 6
            show_hist(api.get_history(ch.sid), n)
        elif cmd == "/agent":
          S["agent"] = onoff(arg, S["agent"])
          print("Режим агента:", "включён" if S["agent"] else "выключен")
        elif cmd == "/think":
          S["think"] = onoff(arg, S["think"])
          print("Мышление:", "включено" if S["think"] else "выключено")
        elif cmd == "/show":
          S["show"] = onoff(arg, S["show"])
          print("Показ мыслей:", "да" if S["show"] else "нет")
        elif cmd == "/search":
          S["search"] = onoff(arg, S["search"])
          print("Поиск:", "включено" if S["search"] else "выключено")
        elif cmd in ("/img", "/file"):
          if not arg:
            print("Укажите путь, например: /img C:/Users/Public/photo.jpg")
          else:
            fid = api.upload_file(arg.strip("\"'"))
            pending.append(fid)
            print("Прикреплено (%d). Напишите сообщение, чтобы отправить файл." % len(pending))
        elif cmd == "/multi":
          print("Вставьте текст и завершите строкой /end")
          lines = []
          while True:
            line = input()
            if line.strip() == "/end":
              break
            lines.append(line)
          msg = "\n".join(lines).strip() or None
        elif cmd == "/save":
          if not last:
            print("Нет ответа для сохранения.")
          else:
            f = Path(arg or "odpowiedz.txt").expanduser()
            f.write_text(last, encoding="utf-8")
            print("Сохранено:", f)
        elif cmd == "/open":
          if not arg.isdigit() or not 1 <= int(arg) <= len(FILE_LINKS):
            print("Укажите номер файла из ответа, например /open 1.")
          else:
            path = Path(FILE_LINKS[int(arg) - 1])
            if not path.is_file():
              print("Файл больше не найден:", path)
            else:
              subprocess.Popen(["explorer.exe", "/select,", str(path)])
        elif cmd == "/sys":
          if arg:
            SYSF.write_text(arg, encoding="utf-8")
            print("Сохранено (действует в новых чатах).")
          else:
            print(SYSF.read_text("utf-8") or "(pusty)")
        elif cmd == "/rename":
          if not ch.sid or not arg:
            print("Чат ещё не создан или название не указано.")
          else:
            api.rename_session(ch.sid, arg)
            if getattr(ch, "archive", None):
              archive_action(ch.archive.set_title, arg)
            print("Название изменено.")
        elif cmd == "/del":
          if not ch.sid:
            print("Этот чат ещё не создан.")
          elif input("Удалить чат из аккаунта? (д/н) ").strip().lower() in ("t", "д", "да", "y", "yes"):
            api.delete_session(ch.sid)
            print("Удалено.")
            return True
        elif cmd == "/debug":
          on = onoff(arg, api.DEBUG)
          api.set_debug(on)
          print("Debug:", "включён" if on else "выключен")
        elif cmd == "/token":
          renew_token()
        else:
          print("Неизвестная команда. /help")
      except api.InvalidTokenError:
        notify(error=True)
        if renew_token():
          print("Токен обновлён. Повторите команду.")
      except Exception as e:
        print("Ошибка:", e)
        timestamp()
        notify(error=True)
    if not msg:
      continue

    prompt = msg
    if not ch.started:
      sysmsg = SYSF.read_text("utf-8").strip()
      # Doklejamy instrukcje narzędzi z tools.py do promptu systemowego
      tool_inst = tools_prompt(ws)
      combined_sys = (
          (sysmsg + "\n\n" if sysmsg else "")
          + tool_inst
          + "\n\n[ИНСТРУКЦИЯ ПОЛЬЗОВАТЕЛЯ]\n"
          + msg
      )
      prompt = (
          "[СИСТЕМНЫЕ ИНСТРУКЦИИ, соблюдай их на протяжении всей"
          " беседы]\n"
          + combined_sys
      )
    else:
      # Jeśli czat już trwa, a model pyta o narzędzia, też upewniamy się, że wie jak ich używać
      # (można też wkleić tools_prompt na stałe do system.txt)
      pass

    if not getattr(ch, "archive", None):
      ch.archive = archive_action(ChatArchive, ARCHIVE_DIR, msg.splitlines()[0][:80], ch.sid)
    if ch.archive:
      archive_action(ch.archive.append, "user", msg)
    ans = run_agent_loop(ch, prompt, pending)
    if ch.archive:
      archive_action(ch.archive.bind, ch.sid)
    if ans is not None:
      notify()
      ch.started = True
      pending = []
      last = ans
    else:
      notify(error=True)


def main():
  print("DeepSeek — чат с агентом")
  while True:
    ch = menu()
    if ch is None:
      break
    if not run_chat(ch):
      break
  print("До свидания!")


if __name__ == "__main__":
  main()
