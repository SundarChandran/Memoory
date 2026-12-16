#!/usr/bin/env bash
# Deploys (or updates) Memoory on the cluster. Run on the VM, from the repo folder.
#
#   ./deploy/scripts/deploy.sh                        # images tagged "latest"
#   IMAGE_TAG=<commit sha> ./deploy/scripts/deploy.sh # exactly that build (the deploy workflow does this)
#   IMAGE_TAG=<commit sha> ./deploy/scripts/deploy.sh --print   # only print the manifests (used by CI)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
NS=memoory
TAG="${IMAGE_TAG:-}"
PRINT_ONLY=false
[[ "${1:-}" == "--print" ]] && PRINT_ONLY=true

if [[ -n "$TAG" && ! "$TAG" =~ ^[0-9a-f]{40}$ ]]; then
  echo "IMAGE_TAG must be a full 40-character commit sha, got: $TAG" >&2
  exit 1
fi
if [[ ! -f "$REPO_DIR/deploy/k8s/site.env" ]]; then
  echo "Missing deploy/k8s/site.env: cp deploy/k8s/site.env.example deploy/k8s/site.env and fill it in." >&2
  exit 1
fi

# What to apply: deploy/k8s as it is (tag "latest"), or a tiny overlay on top
# of it that only changes the image tags. The overlay is written fresh each time
# into deploy/.release (not in Git).
target="$REPO_DIR/deploy/k8s"
if [[ -n "$TAG" ]]; then
  target="$REPO_DIR/deploy/.release"
  mkdir -p "$target"
  cat > "$target/kustomization.yaml" <<YAML
# Written by deploy.sh: deploy/k8s with the images pinned to commit ${TAG}.
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../k8s
images:
  - name: ghcr.io/sundarchandran/memoory-backend
    newTag: "${TAG}"
  - name: ghcr.io/sundarchandran/memoory-frontend
    newTag: "${TAG}"
YAML
fi

if $PRINT_ONLY; then
  kubectl kustomize "$target"
  exit 0
fi

if ! kubectl -n "$NS" get secret memoory-secrets >/dev/null 2>&1; then
  echo "Missing secrets: run ./deploy/scripts/create-secrets.sh first." >&2
  exit 1
fi

echo "==> Applying manifests (images: ${TAG:-latest})"
kubectl apply -k "$target"

# With "latest" the manifests don't change when a new build is published, so a
# restart is needed to pull it. With a commit tag the new tag itself starts the
# rolling update.
if [[ -z "$TAG" ]]; then
  echo "==> Restarting backend and frontend to pull the newest images"
  kubectl -n "$NS" rollout restart deployment/backend deployment/frontend
fi

echo "==> Waiting for everything to be ready"
if ! {
  kubectl -n "$NS" rollout status statefulset/postgres --timeout=300s &&
  kubectl -n "$NS" rollout status statefulset/storage --timeout=300s &&
  kubectl -n "$NS" rollout status deployment/backend --timeout=900s &&   # a new ~1 GB image takes a while
  kubectl -n "$NS" rollout status deployment/frontend --timeout=300s
}; then
  # The old pods keep serving (maxUnavailable: 0), so the site stays up.
  echo "Rollout did not finish. The previous version is still serving. Pods:" >&2
  kubectl -n "$NS" get pods >&2
  echo "Logs: kubectl -n $NS logs deploy/backend [-c migrate]" >&2
  exit 1
fi
# Ollama (the fallback LLM) is not waited for: the app works without it, and
# its first start downloads a ~2 GB model. `kubectl -n memoory logs ollama-0` shows progress.

echo
kubectl -n "$NS" get pods,ingress
echo
kubectl -n "$NS" get certificate 2>/dev/null || true
domain="$(grep -E '^DOMAIN=' "$REPO_DIR/deploy/k8s/site.env" | cut -d= -f2-)"
echo "Deployed ${TAG:-latest}. Open https://${domain}"
