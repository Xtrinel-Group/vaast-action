#!/usr/bin/env python3
"""Stand-in for `gh api` in the release and cosign-pin-watch scripts' tests.

Reads the fake repository state from $FAKE_GH_STATE (JSON) and logs every
call to $FAKE_GH_LOG. Only the jq expressions release.sh uses are known;
any other expression is an error, so a changed query can't silently pass.
"""

import json
import os
import re
import sys


def jq(expr, data):
    if expr == ".sha":
        return data["sha"]
    if expr == ".status":
        return data["status"]
    if expr == '[.check_runs[] | select(.app.slug == "github-actions")][0].conclusion // "missing"':
        runs = [r for r in data["check_runs"] if r["app"]["slug"] == "github-actions"]
        return runs[0]["conclusion"] if runs and runs[0]["conclusion"] is not None else "missing"
    if expr == '.tag_name + " " + .published_at':
        return f'{data["tag_name"]} {data["published_at"]}'
    if expr == ".html_url":
        return data["html_url"]
    if expr == ".[] | select(.pull_request == null) | .title":
        return "\n".join(i["title"] for i in data if i.get("pull_request") is None)
    m = re.fullmatch(r'\.\[\] \| select\(\.ref == "(refs/tags/[^"]+)"\) \| \.object\.type \+ " " \+ \.object\.sha',
                     expr)
    if m:
        return "\n".join(f'{r["object"]["type"]} {r["object"]["sha"]}' for r in data if r["ref"] == m.group(1))
    raise SystemExit(f"fake gh: unknown jq expression {expr!r}")


def main(argv):
    state = json.load(open(os.environ["FAKE_GH_STATE"]))
    with open(os.environ["FAKE_GH_LOG"], "a") as log:
        log.write(json.dumps(argv) + "\n")
    if argv[:1] != ["api"]:
        raise SystemExit("fake gh: only `gh api` is supported")
    args = argv[1:]
    method, expr, path, fields = "GET", None, None, {}
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-X":
            method = args[i + 1]
            i += 2
        elif a == "--jq":
            expr = args[i + 1]
            i += 2
        elif a == "--paginate":
            i += 1
        elif a in ("-f", "-F"):
            k, v = args[i + 1].split("=", 1)
            fields[k] = v
            i += 2
        else:
            path = a
            i += 1
    key = f"{method} {path}"
    if key not in state:
        print(json.dumps({"message": "Not Found", "status": "404"}))
        print(f"gh: Not Found (HTTP 404) {key}", file=sys.stderr)
        return 1
    data = state[key]
    if expr is None:
        print(json.dumps(data))
    else:
        out = jq(expr, data)
        if out:
            print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
