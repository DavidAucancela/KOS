#!/usr/bin/python3
"""Guarda los eventos de pantalla de macOS antes de que el sistema los olvide (doc 18 §4.2).

Lo ejecuta `launchd` cada hora. Solo biblioteca estándar y Python 3.9 (el de macOS): tiene
que funcionar sin Docker ni el entorno de KOS. `make activity-install` lo copia fuera de
`~/Documents`, que macOS protege de los procesos en segundo plano.
"""

import re
import subprocess
import sys
from pathlib import Path

DIRECTORY = Path.home() / ".kos" / "activity"
STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [-+]\d{4} ")
WANTED = re.compile(r"^.{25} (Notification\s+Display is turned|Sleep\s+Entering Sleep|Start\s)")


def relevant(lines):
    """Encendidos, apagados, suspensiones y reinicios; además la última señal antes de
    cada reinicio y la última del registro, que cierran los tramos sin apagado."""
    kept, previous = [], None
    for line in lines:
        if not STAMP.match(line):
            continue
        line = line.rstrip()
        if WANTED.match(line):
            if re.match(r"^.{25} Start\s", line) and previous:
                kept.append(previous)
            kept.append(line)
        previous = line
    if previous:
        kept.append(previous)
    return kept


def excluded_ranges(directory):
    """Rangos que el usuario pidió olvidar (`scripts/activity.py forget`)."""
    path = directory / "excluded.txt"
    if not path.exists():
        return []
    return [tuple(line.split("|")) for line in path.read_text().splitlines() if "|" in line]


def merge(existing, new, ranges):
    seen = set(existing)
    merged = list(existing)
    for line in new:
        if line in seen or any(start <= line[:19] < end for start, end in ranges):
            continue
        seen.add(line)
        merged.append(line)
    return merged


def main():
    log = subprocess.run(
        ["/usr/bin/pmset", "-g", "log"],
        stdout=subprocess.PIPE,
        timeout=120,
        check=True,
    ).stdout.decode("utf-8", "replace")
    new = relevant(log.splitlines())
    if not any("Display is turned" in line for line in new):
        print("pmset no devolvió eventos de pantalla: ¿cambió el formato?", file=sys.stderr)
        return 1
    DIRECTORY.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = DIRECTORY / "pmset.log"
    existing = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    merged = merge(existing, new, excluded_ranges(DIRECTORY))
    temporary = target.with_suffix(".tmp")
    temporary.write_text("\n".join(merged) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
