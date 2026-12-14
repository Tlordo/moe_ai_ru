import sys
import os

sys.path.insert(0, '.')

print('Python version:', sys.version)
print('Working dir:', os.getcwd())

# Try to import the modules
try:
    from app.config import Config
    print('app.config: OK')
except Exception as e:
    print(f'app.config ERROR: {e}')

try:
    import json
    with open('config.json', 'r', encoding='utf-8') as f:
        d = json.load(f)
    print('config.json: OK - loaded, keys:', list(d.keys()))
except Exception as e:
    print(f'config.json ERROR: {e}')

try:
    import py_compile
    py_compile.compile('main.py', doraise=True)
    print('main.py: OK - compiles')
except Exception as e:
    print(f'main.py ERROR: {e}')

try:
    py_compile.compile('app/settings_dialog.py', doraise=True)
    print('app/settings_dialog.py: OK - compiles')
except Exception as e:
    print(f'app/settings_dialog.py ERROR: {e}')

try:
    py_compile.compile('app/internet.py', doraise=True)
    print('app/internet.py: OK - compiles')
except Exception as e:
    print(f'app/internet.py ERROR: {e}')

try:
    py_compile.compile('app/actions.py', doraise=True)
    print('app/actions.py: OK - compiles')
except Exception as e:
    print(f'app/actions.py ERROR: {e}')