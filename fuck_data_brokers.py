#!/usr/bin/env python3
"""Run f*ck_data_brokers straight from a download of this repository:

    python fuck_data_brokers.py          the menu
    python fuck_data_brokers.py --help   every command

Installed with pip, the same thing is the command `fuck-data-brokers`. The code lives in src/fuck_data_brokers;
this file only points Python at it, so commands, MCP settings and schedules that name this file keep working."""
import importlib
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / 'src'

if (SOURCE / 'fuck_data_brokers' / 'cli.py').is_file():
    sys.path.insert(0, str(SOURCE))
else:
    # Downloaded on its own, without the src folder: use a copy installed with pip, if there is one. This file's
    # folder is first on the path, and there `fuck_data_brokers` would mean this very file, so it is taken off.
    sys.path[:] = [folder for folder in sys.path if Path(folder or '.').resolve() != SOURCE.parent]

if __name__ != '__main__':
    # Imported rather than run (`import fuck_data_brokers` in this folder): hand over the package itself.
    sys.modules.pop(__name__, None)
    sys.modules[__name__] = importlib.import_module('fuck_data_brokers')
else:
    try:
        from fuck_data_brokers import main
    except ImportError:
        sys.exit('The src folder that holds the tool is not next to this file, and no installed copy was found.\n'
                 'Download the whole repository (the green Code button, then Download ZIP),\n'
                 'or install it with:  pip install fuck-data-brokers')
    sys.exit(main() or 0)
