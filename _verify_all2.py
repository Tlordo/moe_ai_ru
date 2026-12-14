import py_compile
import json
import sys
import os

print("=== Verifying all files ===\n")

# Check JSON files
json_files = ['config.json', 'config.default.json']
for fname in json_files:
    path = os.path.join('D:\\ii2\\moe_ai_ru', fname)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            json.load(f)
        print(f'{fname}: OK - valid JSON')
    except Exception as e:
        print(f'{fname}: ERROR - {e}')

# Check Python files
py_files = ['main.py', 'app/settings_dialog.py', 'app/internet.py', 'app/actions.py']
for fname in py_files:
    path = os.path.join('D:\\ii2\\moe_ai_ru', fname)
    try:
        py_compile.compile(path, doraise=True)
        print(f'{fname}: OK - compiles successfully')
    except Exception as e:
        print(f'{fname}: ERROR - {e}')

print("\n=== Done ===")