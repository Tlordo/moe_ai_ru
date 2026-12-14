import subprocess
result = subprocess.run(
    [sys.executable, '-c', 'from PySide6.QtWidgets import QApplication; print("PySide6 OK")'],
    capture_output=True, text=True, cwd='D:\\ii2\\moe_ai_ru'
)
print('STDOUT:', result.stdout)
print('STDERR:', result.stderr)
print('Return code:', result.returncode)