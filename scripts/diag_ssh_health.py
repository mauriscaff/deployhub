import os
import sys

import paramiko

REMOTE_COMMAND = r"""
printf 'host: '
hostname
printf 'uptime: '
uptime
printf 'kernel: '
uname -r
printf '\ndisk:\n'
df -h / /var/lib/rancher 2>/dev/null || df -h
printf '\nmem:\n'
free -h
printf '\nrke2 services:\n'
systemctl is-active rke2-server 2>/dev/null || true
systemctl is-active rke2-agent 2>/dev/null || true
printf '\nnodes:\n'
/var/lib/rancher/rke2/bin/kubectl get nodes -o wide 2>/dev/null || \
  kubectl get nodes -o wide 2>/dev/null || true
printf '\nnon-running pods:\n'
/var/lib/rancher/rke2/bin/kubectl get pods -A \
  --field-selector=status.phase!=Running,status.phase!=Succeeded 2>/dev/null || \
  kubectl get pods -A \
  --field-selector=status.phase!=Running,status.phase!=Succeeded 2>/dev/null || true
printf '\nargocd svc:\n'
/var/lib/rancher/rke2/bin/kubectl get svc -n argocd 2>/dev/null || \
  kubectl get svc -n argocd 2>/dev/null || true
"""


def main() -> int:
    password = os.environ.get("DH_SSH_PASSWORD")
    if not password:
        print("DH_SSH_PASSWORD is required", file=sys.stderr)
        return 2

    host = os.environ.get("DH_SSH_HOST", "10.1.7.46")
    username = os.environ.get("DH_SSH_USER", "root")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=host,
        username=username,
        password=password,
        timeout=10,
        banner_timeout=10,
        auth_timeout=10,
        look_for_keys=False,
        allow_agent=False,
    )
    try:
        _, stdout, stderr = client.exec_command(REMOTE_COMMAND, timeout=40)
        sys.stdout.write(stdout.read().decode(errors="replace"))
        sys.stderr.write(stderr.read().decode(errors="replace"))
        return stdout.channel.recv_exit_status()
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
