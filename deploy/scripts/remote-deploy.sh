#!/usr/bin/env bash
# Runs on the VM when GitHub Actions connects with the deploy key.
#
# The key is installed with command="<this script>" in ~/.ssh/authorized_keys
# (see setup-deploy-key.sh). So whatever the client asks to run, SSH runs only
# this script; the requested text arrives in $SSH_ORIGINAL_COMMAND and must be
# a commit sha. A leaked deploy key can only redeploy a commit from main.
set -euo pipefail

# Everything is inside main(), called on the last line: bash reads the whole
# function before running it, so `git checkout` replacing this file mid-run
# can't confuse it.
main() {
  local sha="${SSH_ORIGINAL_COMMAND:-}"
  if [[ ! "$sha" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Expected a full commit sha, got: '$sha'" >&2
    exit 2
  fi

  local repo
  repo="$(cd "$(dirname "$0")/../.." && pwd)"
  cd "$repo"
  export KUBECONFIG="$HOME/.kube/config"

  # One deploy at a time (the workflow also queues them).
  exec 9>/tmp/memoory-deploy.lock
  flock -n 9 || { echo "Another deploy is running." >&2; exit 1; }

  echo "==> Fetching $sha"
  git fetch --quiet origin main
  if ! git merge-base --is-ancestor "$sha" origin/main; then
    echo "$sha is not on main; refusing to deploy it." >&2
    exit 1
  fi
  # Manifests and scripts from exactly the commit being deployed.
  git checkout --quiet --detach "$sha"

  IMAGE_TAG="$sha" ./deploy/scripts/deploy.sh
}

main "$@"
exit
