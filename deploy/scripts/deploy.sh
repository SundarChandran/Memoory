#!/usr/bin/env bash
# Deploys (or updates) Memoory on the cluster. Run on the VM, from the repo folder:
#   git pull && ./deploy/scripts/deploy.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
NS=memoory

if [[ ! -f "$REPO_DIR/deploy/k8s/site.env" ]]; then
  echo "Missing deploy/k8s/site.env: cp deploy/k8s/site.env.example deploy/k8s/site.env and fill it in." >&2
  exit 1
fi
if ! kubectl -n "$NS" get secret memoory-secrets >/dev/null 2>&1; then
  echo "Missing secrets: run ./deploy/scripts/create-secrets.sh first." >&2
  exit 1
fi

echo "==> Applying manifests"
kubectl apply -k "$REPO_DIR/deploy/k8s"

# The images are tagged "latest", so the manifests don't change when a new
# build is published; a restart makes Kubernetes pull the newest one.
# (The deploy workflow will use exact commit tags instead.)
echo "==> Restarting backend and frontend to pull the newest images"
kubectl -n "$NS" rollout restart deployment/backend deployment/frontend

echo "==> Waiting for everything to be ready"
kubectl -n "$NS" rollout status statefulset/postgres --timeout=300s
kubectl -n "$NS" rollout status statefulset/storage --timeout=300s
kubectl -n "$NS" rollout status deployment/backend --timeout=900s   # first pull of the ~1 GB image takes a while
kubectl -n "$NS" rollout status deployment/frontend --timeout=300s

echo
kubectl -n "$NS" get pods,ingress
echo
kubectl -n "$NS" get certificate 2>/dev/null || true
domain="$(grep -E '^DOMAIN=' "$REPO_DIR/deploy/k8s/site.env" | cut -d= -f2-)"
echo "Open https://${domain} (the first certificate can take a minute or two)."
