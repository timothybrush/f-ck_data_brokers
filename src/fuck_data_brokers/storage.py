"""Where the tool keeps your things: one state file and an outbox folder in your home, and the lists shipped with it."""

import json
import os
from pathlib import Path

from . import pages


# The lists shipped with the tool: brokers.json, more_brokers.json, platforms.json and learned.json.
DATA = Path(__file__).resolve().parent / 'data'


def home():
    path = Path(os.environ.get('FDB_HOME') or Path.home() / '.fuck_data_brokers')
    path.mkdir(parents=True, exist_ok=True)
    return path


def load():
    file = home() / 'state.json'
    if not file.exists():
        return {'profile': None, 'brokers': {}, 'requests': {}}
    return json.loads(file.read_text(encoding='utf-8'))


def save(state):
    file = home() / 'state.json'
    temp = file.with_suffix('.tmp')
    temp.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding='utf-8')
    os.replace(temp, file)
    try:
        os.chmod(file, 0o600)
    except OSError:
        pass
    pages.refresh_pages(state)


def outbox(name):
    (home() / 'outbox').mkdir(exist_ok=True)
    return home() / 'outbox' / name
