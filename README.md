# DeepSeek Agent for FREE

[English](#english) | [Русский](#русский)

## English

A DeepSeek console client with tools and a local chat archive.

### Running on Windows

Double-click `start.bat`. If Python is missing, the script attempts to install Python 3.12 using Windows Package Manager (`winget`), install the dependencies, and start the client.

On first launch, enter your DeepSeek web session token. The client stores it in the local `config.json` file, which is excluded from Git. **Do not share your token or `config.json`.** The token is visible when entered in the console.

### Getting your token

1. Sign in at [chat.deepseek.com](https://chat.deepseek.com/) and open a chat.
2. Press **F12** and open the **Network** tab.
3. Refresh the chat page. Select a request named `create` on `chat.deepseek.com`.
4. Open **Headers**, then find **Request Headers**.
5. Find the `authorization` header. Copy the value after `Bearer `, without the space or the word `Bearer`.
6. Return to the console, paste the token, and press **Enter**.

### Running manually

```powershell
python -m pip install -r requirements.txt
python chat.py
```

Local chat copies are stored in `workspace/история_чатов/` and are excluded from Git. Choose `l` in the menu to read one. If the original chat is available in the current account, you can continue it on the server.

`system.txt` and `workspace/notatka.txt` are included in the repository. The system instructions are sent to the model when a new chat begins.

---

## Русский

Консольный клиент DeepSeek с инструментами и локальным архивом чатов.

### Запуск в Windows

Откройте `start.bat` двойным щелчком. Если Python не установлен, скрипт попытается установить Python 3.12 через Windows Package Manager (`winget`), установить зависимости и запустить программу.

При первом запуске введите токен веб-сессии DeepSeek. Он сохраняется в локальном файле `config.json`, исключённом из Git. **Не публикуйте токен и не передавайте никому `config.json`.** При вводе в консоли токен виден.

### Как получить токен

1. Войдите на [chat.deepseek.com](https://chat.deepseek.com/) и откройте чат.
2. Нажмите **F12** и перейдите на вкладку **Сеть** (Network).
3. Обновите страницу. Выберите запрос `create` к `chat.deepseek.com`.
4. Откройте **Заголовки** (Headers) и найдите **Заголовки запроса** (Request Headers).
5. Найдите заголовок `authorization`. Скопируйте значение после `Bearer `, без пробела и слова `Bearer`.
6. Вернитесь в консоль, вставьте токен и нажмите **Enter**.

### Ручной запуск

```powershell
python -m pip install -r requirements.txt
python chat.py
```

Локальные копии чатов хранятся в `workspace/история_чатов/` и исключены из Git. Чтобы прочитать копию, выберите `l` в меню. Если оригинал чата доступен в текущем аккаунте, можно продолжить его на сервере.

`system.txt` и `workspace/notatka.txt` входят в репозиторий. Системная инструкция передаётся модели в начале нового чата.
