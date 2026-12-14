#!/usr/bin/env python3
"""Run pytest and end with a cargo-style result line.

    python mutations/pytest_result_line.py <pytest args...>

vaast-app's scripts/mutation_check.py counts tests from lines like
`test result: ok. 3 passed; 0 failed`; this prints one for a pytest run.
Errors count as failures. Exit status is pytest's.
"""

import re
import subprocess
import sys

p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rfE", "-p", "no:cacheprovider", *sys.argv[1:]],
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
print(p.stdout)
counts = {k: int(n) for n, k in re.findall(r"(\d+) (passed|failed|errors?)", p.stdout.splitlines()[-1] if p.stdout.strip() else "")}
passed, failed = counts.get("passed", 0), counts.get("failed", 0) + counts.get("error", 0) + counts.get("errors", 0)
names = re.findall(r"^(?:FAILED|ERROR) (\S+)", p.stdout, re.M)
if names:
    print("failures:")
    for n in names:
        print("    " + re.sub(r"[^\w:]", "::", n))
print(f"test result: {'FAILED' if failed or p.returncode else 'ok'}. {passed} passed; {failed} failed")
sys.exit(p.returncode)
