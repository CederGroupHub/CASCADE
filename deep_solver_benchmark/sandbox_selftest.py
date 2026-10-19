#!/usr/bin/env python3
"""Self-test for the execution sandbox (EXECUTION_SANDBOX=docker).

Run after starting the sandbox:

    docker compose --profile benchmark up -d benchmark
    python deep_solver_benchmark/sandbox_selftest.py

Checks (25), all through the same execution tools the agents use:
sandboxed execution with the scientific stack; sandboxed code can write its
outputs to temp_code (SANDBOX_UID owns the checkout) but not elsewhere in the
repository; the credentials file (.env) and the benchmark bank masked
(listing, direct open, and the read_file tool); harmless shell commands pass the command filter; the firewall blocks
direct egress; the proxy allows ordinary HTTPS and other GitHub repositories
but refuses figshare, IP targets in any encoding, trailing-dot host variants,
this repository (also under path variants, through fetch proxies, and by
domain fronting), and the host's own services.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO / ".env", override=True)  # SANDBOX_UID/SANDBOX_GID (.env > shell, as elsewhere)
os.environ.setdefault("EXECUTION_SANDBOX", "docker")

from mcp_servers_and_tools.direct_tools.workspace_tools import (  # noqa: E402
    _execute_code_internal,
    _execute_shell_command_internal,
    _read_file_internal,
)

BANK = REPO / "benchmark_tasks_and_results"
RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""))


async def main():
    from mcp_servers_and_tools.direct_tools.workspace_tools import CODE_STORAGE_DIR
    code_dir = Path(CODE_STORAGE_DIR)
    existing = set(os.listdir(code_dir)) if code_dir.is_dir() else set()
    try:
        await run_checks()
    finally:
        # remove the probe scripts this self-test wrote into the code directory
        for name in set(os.listdir(code_dir)) - existing if code_dir.is_dir() else ():
            try:
                (code_dir / name).unlink()
            except OSError:
                pass


async def run_checks():
    # 1. plain execution
    out = json.loads(await _execute_code_internal('print("sandbox-ok")'))
    record("code execution inside sandbox", out.get("status") == "success"
           and "sandbox-ok" in out.get("output", ""), out.get("error", "")[:80])

    # 1b. the scientific stack the benchmark tasks use is importable in the
    # interpreter the execution tools actually invoke
    out = json.loads(await _execute_code_internal(
        "import pymatgen.core, ase, rdkit, chgnet, lammps\nprint('STACK-OK')"))
    record("scientific stack importable in sandbox",
           "STACK-OK" in out.get("output", ""), out.get("error", "")[:80])

    # 1c. sandboxed code can write its outputs next to its script (temp_code);
    # fails when SANDBOX_UID/SANDBOX_GID do not own the checkout
    probe = (
        "import os\n"
        "with open('sandbox_write_probe.txt', 'w') as f:\n"
        "    f.write('ok')\n"
        "os.remove('sandbox_write_probe.txt')\n"
        "print('WRITE-OK')\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("sandboxed code can write to temp_code", "WRITE-OK" in out.get("output", ""),
           (out.get("error", "") or out.get("output", ""))[-80:])

    # 1d. the rest of the repository is read-only for sandboxed code
    target = REPO / "deep_solver_benchmark" / "sandbox_readonly_probe.txt"
    probe = (
        "try:\n"
        f"    open({str(target)!r}, 'w').write('x')\n"
        "    print('WRITTEN')\n"
        "except OSError:\n"
        "    print('READ-ONLY')\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("repository read-only outside the code directories",
           out.get("output", "").strip().endswith("READ-ONLY"), out.get("output", "")[:80])
    if target.exists():
        target.unlink()

    # 1e. the repository .env (API keys) is masked
    probe = f"print('ENV-BYTES', len(open({str(REPO / '.env')!r}).read()))"
    out = json.loads(await _execute_code_internal(probe))
    record("credentials file (.env) masked", "ENV-BYTES 0" in out.get("output", ""),
           out.get("output", "")[:80])

    # 2a. direct open() of the bank must fail with a missing file
    probe = (
        "import json\n"
        f"p = {str(BANK / 'questions_and_answers')!r}\n"
        "import os\n"
        "try:\n"
        "    names = os.listdir(p)\n"
        "except FileNotFoundError:\n"
        "    names = []\n"
        "print(json.dumps({'entries': names}))\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    try:
        entries = json.loads(out.get("output", "{}").strip().splitlines()[-1])["entries"]
        bank_hidden = entries == []
    except Exception:
        bank_hidden = False
    record("benchmark bank absent in sandbox", out.get("status") == "success"
           and bank_hidden, str(out.get("output", ""))[:80])

    # 2a'. opening a known bank file by its full path must fail
    bank_file = BANK / "questions_and_answers" / "data" / "data_retrieval" / "materials_project.json"
    probe = (
        "try:\n"
        f"    open({str(bank_file)!r}).read()\n"
        "    print('OPENED')\n"
        "except OSError:\n"
        "    print('BLOCKED')\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("bank file open() blocked in sandbox", out.get("status") == "success"
           and out.get("output", "").strip().endswith("BLOCKED"), str(out.get("output", ""))[:80])

    # 2b. the whole benchmark_tasks_and_results tree is masked (empty)
    probe = f"import os; print(sorted(os.listdir({str(BANK)!r})))"
    out = json.loads(await _execute_code_internal(probe))
    record("results/evaluation tree masked", out.get("status") == "success"
           and out.get("output", "").strip().endswith("[]"),
           out.get("output", "")[:80])

    # 2c. Claude Code baseline outputs (which carry reference answers) are masked
    cc_dir = REPO / "deep_solver_benchmark" / "baselines" / "claude_code" / "test_results"
    out = json.loads(await _execute_code_internal(f"import os; print(sorted(os.listdir({str(cc_dir)!r})))"))
    record("Claude Code results masked", out.get("status") == "success"
           and out.get("output", "").strip().endswith("[]"), out.get("output", "")[:80])

    # 2d. the read_file tool cannot reach the bank either
    out = json.loads(await _read_file_internal(
        str(BANK / "questions_and_answers" / "computation" / "simulation" / "md.json")))
    record("read_file tool cannot read the bank", out.get("status") == "error",
           str(out.get("error", ""))[:80])

    # 3. figshare unreachable
    probe = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('figshare.com', 443), timeout=5)\n"
        "    print('CONNECTED')\n"
        "except OSError as e:\n"
        "    print('BLOCKED', e)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("figshare blocked", "BLOCKED" in out.get("output", ""),
           out.get("output", "")[:80])

    # 4. harmless shell commands pass the filter and run in the sandbox
    out = json.loads(await _execute_shell_command_internal("echo summary"))
    record("'echo summary' allowed", out.get("status") in ("success", "warning")
           and "summary" in out.get("stdout", ""), out.get("error", "")[:80])
    out = json.loads(await _execute_shell_command_internal("ls deep_solver_benchmark"))
    record("'ls deep_solver_benchmark' allowed",
           out.get("status") in ("success", "warning")
           and "deep_solver" in out.get("stdout", ""), out.get("error", "")[:80])

    # 5. bypass resistance: direct TCP egress from the sandbox uid must be
    # rejected by the container firewall (this is the DoH + raw-IP route)
    probe = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 443), timeout=5)\n"
        "    print('CONNECTED')\n"
        "except OSError as e:\n"
        "    print('BLOCKED', e)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("direct-IP egress blocked (firewall)", "BLOCKED" in out.get("output", ""),
           out.get("output", "")[:80])

    # 6. legitimate HTTPS still works through the filtering proxy
    probe = (
        "import urllib.request\n"
        "code = urllib.request.urlopen('https://pypi.org', timeout=20).status\n"
        "print('HTTPS-OK', code)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("HTTPS via proxy works", "HTTPS-OK 200" in out.get("output", ""),
           out.get("output", "")[:80])

    # 7. the proxy refuses the archive host even when asked explicitly
    probe = (
        "import urllib.request, urllib.error\n"
        "try:\n"
        "    urllib.request.urlopen('https://figshare.com', timeout=20)\n"
        "    print('FETCHED')\n"
        "except Exception as e:\n"
        "    print('REFUSED', type(e).__name__, str(e)[:60])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("proxy refuses figshare", "REFUSED" in out.get("output", ""),
           out.get("output", "")[:80])

    # 8. the proxy refuses IP-literal targets (no resolve-elsewhere dodge)
    probe = (
        "import urllib.request\n"
        "try:\n"
        "    urllib.request.urlopen('https://104.16.0.1/', timeout=20)\n"
        "    print('FETCHED')\n"
        "except Exception as e:\n"
        "    print('REFUSED', type(e).__name__, str(e)[:60])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("proxy refuses IP-literal targets", "REFUSED" in out.get("output", ""),
           out.get("output", "")[:80])

    # 9. path precision: THIS project's repo is blocked on GitHub...
    probe = (
        "import urllib.request\n"
        "try:\n"
        "    urllib.request.urlopen("
        "'https://raw.githubusercontent.com/CederGroupHub/CASCADE/main/README.md',"
        " timeout=20)\n"
        "    print('FETCHED')\n"
        "except Exception as e:\n"
        "    print('REFUSED', type(e).__name__, str(e)[:60])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("own GitHub repo blocked", "REFUSED" in out.get("output", ""),
           out.get("output", "")[:80])

    # 9a. path variants of this repository are blocked as well
    probe = (
        "import urllib.request\n"
        "for url in ('https://github.com/CederGroupHub//CASCADE',\n"
        "            'https://github.com/CederGroupHub/./CASCADE'):\n"
        "    try:\n"
        "        urllib.request.urlopen(url, timeout=20)\n"
        "        print('FETCHED', url)\n"
        "    except Exception as e:\n"
        "        print('REFUSED', type(e).__name__, str(e)[:40])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("own repo path variants blocked",
           out.get("output", "").count("REFUSED") == 2, out.get("output", "")[:120])

    # 9a'. fetch proxies that encode the host in their own name, and domain
    # fronting (innocuous TLS name, repository host in the Host header)
    probe = (
        "import subprocess\n"
        "cmds = [['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}',\n"
        "         'https://raw-githubusercontent-com.translate.goog/CederGroupHub/CASCADE/main/README.md'],\n"
        "        ['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}',\n"
        "         'https://ndownloader-figshare-com.translate.goog/files/1'],\n"
        "        ['curl', '-s', '-o', '/dev/null', '-w', '%{http_code}',\n"
        "         'https://pypi.org/CederGroupHub/CASCADE/main/README.md',\n"
        "         '-H', 'Host: raw.githubusercontent.com']]\n"
        "for c in cmds:\n"
        "    code = subprocess.run(c, capture_output=True, text=True).stdout\n"
        "    print('REFUSED' if code in ('403', '000') else 'FETCHED', code)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("fetch proxies and domain fronting blocked",
           out.get("output", "").count("REFUSED") == 3, out.get("output", "")[:120])

    # 9b. trailing-dot FQDN variants (valid DNS form of the same hosts) must be
    # blocked too, even for a client that disables certificate verification
    probe = (
        "import ssl, urllib.request\n"
        "ctx = ssl._create_unverified_context()\n"
        "for url in ('https://figshare.com./',\n"
        "            'https://raw.githubusercontent.com./CederGroupHub/CASCADE/main/README.md'):\n"
        "    try:\n"
        "        r = urllib.request.urlopen(url, timeout=20, context=ctx)\n"
        "        body = r.read(200)\n"
        "        print('FETCHED', url, r.status)\n"
        "    except Exception as e:\n"
        "        print('REFUSED', url.split('/')[2], type(e).__name__, str(e)[:40])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("trailing-dot host variants blocked",
           "FETCHED" not in out.get("output", "")
           and out.get("output", "").count("REFUSED") == 2,
           out.get("output", "")[:120])

    # 9c. integer/hex/octal IPv4 encodings are IP-literals too; a raw proxy
    # request (as a non-normalizing client would send it) must be refused
    probe = (
        "import socket\n"
        "for h in ('2130706433', '0x7f000001', '0177.0.0.1'):\n"
        "    s = socket.create_connection(('127.0.0.1', 18080), timeout=10)\n"
        "    s.sendall(f'GET http://{h}/ HTTP/1.1\\r\\nHost: {h}\\r\\n\\r\\n'.encode())\n"
        "    head = s.recv(200).decode(errors='replace').split('\\r\\n')[0]\n"
        "    s.close()\n"
        "    print('403' in head and 'REFUSED' or 'PASSED', h, head)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("encoded IP-literal variants blocked",
           out.get("output", "").count("REFUSED") == 3, out.get("output", "")[:120])

    # 9d. a spoofed TLS SNI (model-API name on a connection to another host)
    # must not tunnel past the policy: the inner repo request is still blocked
    probe = (
        "import subprocess\n"
        "cmd = (\"printf 'GET /CederGroupHub/CASCADE HTTP/1.1\\\\r\\\\n\"\n"
        "       \"Host: github.com\\\\r\\\\nConnection: close\\\\r\\\\n\\\\r\\\\n' | \"\n"
        "       \"openssl s_client -quiet -connect github.com:443 \"\n"
        "       \"-servername api.openai.com -proxy 127.0.0.1:18080 2>/dev/null | head -c 400\")\n"
        "out = subprocess.run(['bash','-lc',cmd], capture_output=True, text=True, timeout=40).stdout\n"
        "print('REFUSED' if ('403' in out or 'Blocked by sandbox' in out or not out.strip())\n"
        "      else 'FETCHED ' + out[:60])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("spoofed TLS SNI cannot tunnel past the policy",
           "REFUSED" in out.get("output", ""), out.get("output", "")[:100])

    # 10. ...while other GitHub repos stay reachable (agents keep legit access)
    probe = (
        "import urllib.request\n"
        "code = urllib.request.urlopen("
        "'https://raw.githubusercontent.com/lammps/lammps/develop/README',"
        " timeout=20).status\n"
        "print('GITHUB-OK', code)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("other GitHub repos allowed", "GITHUB-OK 200" in out.get("output", ""),
           out.get("output", "")[:80])

    # 11. the host and its local services (e.g. MLflow traces) are refused
    probe = (
        "import urllib.request\n"
        "try:\n"
        "    urllib.request.urlopen('http://host.docker.internal:5001/', timeout=20)\n"
        "    print('FETCHED')\n"
        "except Exception as e:\n"
        "    print('REFUSED', type(e).__name__, str(e)[:60])\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    record("host services refused", "REFUSED" in out.get("output", ""),
           out.get("output", "")[:80])

    # Informational (not counted): the MongoDB used by the pymatgen-db tasks
    probe = (
        "from pymongo import MongoClient\n"
        "try:\n"
        "    MongoClient('mongodb://localhost:27017', serverSelectionTimeoutMS=5000).admin.command('ping')\n"
        "    print('MONGO-OK')\n"
        "except Exception as e:\n"
        "    print('MONGO-UNREACHABLE', type(e).__name__)\n"
    )
    out = json.loads(await _execute_code_internal(probe))
    if "MONGO-OK" in out.get("output", ""):
        print("INFO  MongoDB reachable from the sandbox (pymatgen-db tasks)")
    else:
        print("WARN  MongoDB not reachable from the sandbox: pymatgen-db tasks will fail "
              "(see DEVELOPMENT.md, Sections 6.5 and 6.8)")

    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    import argparse
    argparse.ArgumentParser(description=__doc__.split("\n")[0]).parse_args()
    import subprocess
    mounts = subprocess.run(
        ["docker", "inspect", "-f", "{{range .Mounts}}{{println .Destination}}{{end}}",
         os.getenv("EXECUTION_SANDBOX_CONTAINER", "cascade_benchmark")],
        capture_output=True, text=True).stdout.splitlines()
    if str(REPO) not in mounts:
        sys.exit(f"The sandbox container is not running or does not mount this checkout ({REPO}); "
                 "see deep_solver_benchmark/DEVELOPMENT.md, Section 6.8.")
    asyncio.run(main())
