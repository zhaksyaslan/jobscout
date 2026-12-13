"""Audit tracked files before publishing; never print secret values."""
import pathlib
import subprocess

root=pathlib.Path(__file__).resolve().parents[1]
paths=subprocess.check_output(['git','ls-files','-z'],cwd=root).decode().split('\0')
secrets=[]
env=root/'.env'
if env.exists():
    for line in env.read_text().splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key,value=line.split('=',1)
            value=value.strip().strip('"\'')
            if key.strip().startswith('TELEGRAM_') and len(value)>=6:
                secrets.append(value.encode())
violations=[]
for name in filter(None,paths):
    p=pathlib.Path(name)
    if (name.startswith(('data/','.venv/')) or p.suffix.lower() in ('.pdf','.db','.sqlite','.sqlite3','.session','.pem','.key')
        or (p.name.startswith('.env') and p.name!='.env.example') or '.session-' in p.name):
        violations.append((name,'private data path'))
        continue
    data=subprocess.check_output(['git','show',f':{name}'],cwd=root)
    if any(secret in data for secret in secrets):
        violations.append((name,'credential value found'))
    if b'/Users/' in data and name!='scripts/check_publish.py':
        violations.append((name,'personal absolute path'))
# A public repository also exposes previous commits, not only the current tree.
objects=subprocess.check_output(['git','rev-list','--objects','--all'],cwd=root).decode().splitlines()
for entry in objects:
    parts=entry.split(' ',1)
    if len(parts)!=2:
        continue
    oid,name=parts
    if subprocess.check_output(['git','cat-file','-t',oid],cwd=root).strip()!=b'blob':
        continue
    p=pathlib.Path(name)
    if (name.startswith(('data/','.venv/')) or p.suffix.lower() in ('.pdf','.db','.sqlite','.sqlite3','.session','.pem','.key')
        or (p.name.startswith('.env') and p.name!='.env.example') or '.session-' in p.name):
        violations.append((name,'private data in Git history'))
    data=subprocess.check_output(['git','cat-file','blob',oid],cwd=root)
    if any(secret in data for secret in secrets):
        violations.append((name,'credential value in Git history'))
    if b'/Users/' in data and name!='scripts/check_publish.py':
        violations.append((name,'personal absolute path in Git history'))
if violations:
    for name,reason in violations: print(f'BLOCKED: {name}: {reason}')
    raise SystemExit(1)
print(f'Publish audit passed: {len(list(filter(None,paths)))} tracked files and Git history; no local credential values or private data paths.')
