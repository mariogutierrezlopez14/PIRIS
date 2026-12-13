"""CI local: tests unitarios del backend y del simulador + prueba de aceptación replay.py all.

Uso (desde la raíz del repo):  python tools/ci.py
Para ejecutarlo antes de cada push:  git config core.hooksPath tools/hooks
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

steps = [
    ("Tests backend", [sys.executable, "-m", "pytest", "-q"], os.path.join(ROOT, "backend")),
    ("Tests simulador", [sys.executable, "-m", "pytest", "-q"], os.path.join(ROOT, "simulator")),
    ("replay.py all", [sys.executable, "tools/replay.py", "all", "-q"], ROOT),
]

failed = []
for name, cmd, cwd in steps:
    print(f"\n=== {name} ===", flush=True)
    if subprocess.run(cmd, cwd=cwd).returncode != 0:
        failed.append(name)

print("\nCI correcto" if not failed else f"\nCI fallido: {failed}")
sys.exit(1 if failed else 0)
