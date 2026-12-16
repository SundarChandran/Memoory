#!/usr/bin/env bash
# One-time: create the SSH key GitHub Actions uses to deploy. Run on the VM.
#
#   ./deploy/scripts/setup-deploy-key.sh <public IP of the VM>
#
# - The key may only run remote-deploy.sh (forced command), with no shell, no
#   terminal and no port forwarding.
# - Prints the two values to paste into GitHub, then deletes the private key
#   from the VM: after that it exists only as a GitHub secret.
set -euo pipefail

IP="${1:-}"
if [[ ! "$IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  echo "Usage: $0 <public IP of this VM>" >&2
  exit 1
fi

REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
FORCED="$REPO_DIR/deploy/scripts/remote-deploy.sh"
KEY="$(mktemp -u "$HOME/.memoory-deploy-key.XXXXXX")"
AUTH="$HOME/.ssh/authorized_keys"

if grep -q 'memoory-github-deploy' "$AUTH" 2>/dev/null; then
  echo "A deploy key is already installed. To replace it, delete its line" >&2
  echo "(ending in memoory-github-deploy) from $AUTH and run this again." >&2
  exit 1
fi

umask 077
ssh-keygen -q -t ed25519 -N "" -C memoory-github-deploy -f "$KEY"
trap 'rm -f "$KEY" "$KEY.pub"' EXIT

# Only this script, nothing else ("restrict" turns off forwarding, pty, etc.).
echo "command=\"$FORCED\",restrict $(cat "$KEY.pub")" >> "$AUTH"

cat <<MSG

Deploy key installed (restricted to $FORCED).

Add these to GitHub: Settings > Environments > production > Environment secrets.

--- DEPLOY_SSH_KEY (copy everything between the lines, including BEGIN/END) ---
$(cat "$KEY")
--------------------------------------------------------------------------------

--- DEPLOY_KNOWN_HOSTS (one line) ---
$IP $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)
-------------------------------------

The private key is deleted from this VM when this script exits.
MSG
read -rp "Press Enter once DEPLOY_SSH_KEY is saved in GitHub... "
