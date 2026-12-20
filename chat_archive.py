"""Local, human-readable JSON copies of chat sessions."""
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path


def _filename(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title).strip(' .')[:100]
    if not name or name.upper().split('.')[0] in {
        'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)),
        *(f'LPT{i}' for i in range(1, 10))
    }:
        name = 'Чат'
    return name + '.json'


class ChatArchive:
    def __init__(self, directory, title=None, session_id=None, history=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = None
        self.data = {'title': title or 'Новый чат', 'session_id': session_id,
                     'messages': []}
        if session_id:
            for path in self.directory.glob('*.json'):
                try:
                    data = json.loads(path.read_text(encoding='utf-8'))
                    if isinstance(data, dict) and data.get('session_id') == session_id:
                        self.path, self.data = path, data
                        break
                except (OSError, ValueError):
                    continue
        if self.path is None and history:
            self.data['messages'] = [dict(m) for m in history]
            self.save()

    def set_title(self, title):
        self.data['title'] = title.strip() or 'Новый чат'
        self.save(rename=True)

    def append(self, role, text, **extra):
        self.data['messages'].append({'role': role, 'text': text,
                                      'time': datetime.now().astimezone().isoformat(timespec='seconds'),
                                      **extra})
        self.save()

    def bind(self, session_id):
        if session_id and self.data.get('session_id') != session_id:
            self.data['session_id'] = session_id
            self.save()

    def save(self, rename=False):
        if self.path is None or rename:
            target = self.directory / _filename(self.data['title'])
            if target != self.path and target.exists():
                target = self.directory / (target.stem + ' — ' + uuid.uuid4().hex[:8] + '.json')
        else:
            target = self.path
        temp = self.directory / ('.' + uuid.uuid4().hex + '.tmp')
        try:
            temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            os.replace(temp, target)
            old_path = self.path
            self.path = target
            if old_path is not None and old_path != target:
                old_path.unlink()
        finally:
            temp.unlink(missing_ok=True)
