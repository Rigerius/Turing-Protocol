import atexit
import os
import tempfile
from pathlib import Path
_temp = tempfile.TemporaryDirectory(prefix='turing-tests-')
atexit.register(_temp.cleanup)
os.environ['DATABASE_URL'] = 'sqlite:///' + (Path(_temp.name)/'tests.db').as_posix()
os.environ['SESSION_SECRET'] = 'tests-only-secret'
