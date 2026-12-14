import json
import py_compile
import os

print("=== Checking config.json ===")
try:
    with open('config.json', 'r', encoding='utf-8') as f:
        d = json.load(f)
    print("config.json: OK - loaded successfully")
    print("Keys:", list(d.keys()))
except Exception as e:
    print(f"config.json: ERROR - {e}")

print("\n=== Checking config.default.json ===")
try:
    with open('config.default.json', 'r', encoding='utf-8') as f:
        d = json.load(f)
    print("config.default.json: OK - loaded successfully")
    print("Keys:", list(d.keys()))
except Exception as e:
    print(f"config.default.json: ERROR - {e}")

print("\n=== Checking app/settings_dialog.py ===")
try:
    py_compile.compile('app/settings_dialog.py', doraise=True)
    print("app/settings_dialog.py: OK - compiles successfully")
except Exception as e:
    print(f"app/settings_dialog.py: ERROR - {e}")

print("\n=== Checking app/internet.py ===")
try:
    py_compile.compile('app/internet.py', doraise=True)
    print("app/internet.py: OK - compiles successfully")
except Exception as e:
    print(f"app/internet.py: ERROR - {e}")

print("\n=== Checking app/actions.py ===")
try:
    py_compile.compile('app/actions.py', doraise=True)
    print("app/actions.py: OK - compiles successfully")
except Exception as e:
    print(f"app/actions.py: ERROR - {e}")

print("\n=== Checking main.py ===")
try:
    py_compile.compile('main.py', doraise=True)
    print("main.py: OK - compiles successfully")
except Exception as e:
    print(f"main.py: ERROR - {e}")

print("\n=== All checks complete ===")