import os
import sys

import paramiko

REMOTE_COMMAND = r"""
printf 'tools:\n'
for tool in kubectl docker podman helm systemctl rpm dpkg; do
  printf '%s: ' "$tool"
  command -v "$tool" || true
done
printf '\nPATH argo: '
command -v argo || true
printf 'PATH argocd: '
command -v argocd || true
printf '\nservices:\n'
systemctl list-units --type=service --all 2>/dev/null | grep -Ei 'argo|argocd' || true
printf '\npackages:\n'
(rpm -qa 2>/dev/null || dpkg -l 2>/dev/null) | grep -Ei 'argo|argocd' || true
printf '\nk8s namespaces:\n'
kubectl get ns 2>/dev/null | grep -Ei 'argo|argocd' || true
printf '\nk8s pods:\n'
kubectl get pods -A 2>/dev/null | grep -Ei 'argo|argocd' || true
printf '\ncontainers:\n'
(docker ps -a --format '{{.Names}} {{.Image}}' 2>/dev/null || \
  podman ps -a --format '{{.Names}} {{.Image}}' 2>/dev/null) | \
  grep -Ei 'argo|argocd' || true
printf '\ncontainer images:\n'
(docker images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null || \
  podman images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null) | \
  grep -Ei 'argo|argocd' || true
printf '\nhelm releases:\n'
helm list -A 2>/dev/null | grep -Ei 'argo|argocd' || true
"""


def main() -> int:
    password = os.environ.get("ARGO_SSH_PASSWORD")
    if not password:
        print("ARGO_SSH_PASSWORD is required", file=sys.stderr)
        return 2

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    host = os.environ.get("ARGO_SSH_HOST", "10.1.7.48")
    username = os.environ.get("ARGO_SSH_USER", "root")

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
        _, stdout, stderr = client.exec_command(REMOTE_COMMAND, timeout=30)
        sys.stdout.write(stdout.read().decode(errors="replace"))
        sys.stderr.write(stderr.read().decode(errors="replace"))
        return stdout.channel.recv_exit_status()
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
