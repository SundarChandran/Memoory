#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu VM (Oracle Cloud ARM) as a one-node k3s cluster.
#
# Usage, on the VM, from the repo folder:
#   ./deploy/scripts/setup-vm.sh you@example.com
#
# What it does (safe to run again; each step skips work already done):
#   1. Opens ports 80/443 in the VM's own firewall (Oracle's Ubuntu image blocks
#      everything except SSH, on top of the cloud Security List).
#   2. Installs k3s: Kubernetes in one binary, with Traefik as the ingress.
#   3. Installs cert-manager, which gets free HTTPS certificates from Let's Encrypt.
#   4. Adds the Let's Encrypt issuers, with your email for expiry warnings.
set -euo pipefail

CERT_MANAGER_VERSION="v1.21.3"
K3S_CHANNEL="stable"                       # k3s release channel (tested, current minor)
REPO_DIR="$(cd "$(dirname "$0")/../.." && pwd)"

EMAIL="${1:-}"
# Checked strictly: it's pasted into a YAML file below.
if [[ ! "$EMAIL" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]]; then
  echo "Usage: $0 you@example.com   (email for Let's Encrypt expiry warnings)" >&2
  exit 1
fi

log() { printf '\n==> %s\n' "$*"; }

# ---------- 1. Firewall ----------
# Oracle's image ends the INPUT chain with "REJECT everything", so new rules must
# go *before* that line, not at the end.
allow_input() {
  # $@ = iptables match, e.g. -p tcp --dport 80
  if sudo iptables -C INPUT "$@" -j ACCEPT 2>/dev/null; then
    return                                  # already there
  fi
  local reject_line
  reject_line="$(sudo iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" { print $1; exit }')"
  if [[ -n "$reject_line" ]]; then
    sudo iptables -I INPUT "$reject_line" "$@" -j ACCEPT
  else
    sudo iptables -A INPUT "$@" -j ACCEPT
  fi
}

log "Opening ports 80 and 443 in the VM firewall"
allow_input -p tcp --dport 80
allow_input -p tcp --dport 443
# Pods (10.42.x) and Services (10.43.x) must reach the node itself, e.g. CoreDNS
# talking to the Kubernetes API. Oracle's REJECT rule would block them.
allow_input -s 10.42.0.0/16
allow_input -s 10.43.0.0/16
# Oracle also rejects all forwarded traffic, which breaks pod-to-pod networking.
# Inbound traffic is still limited by the cloud Security List (22, 80, 443 only).
while sudo iptables -C FORWARD -j REJECT --reject-with icmp-host-prohibited 2>/dev/null; do
  sudo iptables -D FORWARD -j REJECT --reject-with icmp-host-prohibited
done

# Keep the rules after a reboot.
if ! command -v netfilter-persistent >/dev/null; then
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q iptables-persistent
fi
sudo netfilter-persistent save

# ---------- 2. k3s ----------
if ! command -v k3s >/dev/null; then
  log "Installing k3s ($K3S_CHANNEL channel)"
  # The official installer; it sets up k3s as a systemd service.
  # --write-kubeconfig-mode 600: the cluster admin file stays readable by root only.
  curl -sfL https://get.k3s.io | INSTALL_K3S_CHANNEL="$K3S_CHANNEL" sh -s - --write-kubeconfig-mode 600
else
  log "k3s already installed: $(k3s --version | head -1)"
fi

# Let the normal user run kubectl without sudo (private copy, mode 600).
mkdir -p "$HOME/.kube"
sudo install -m 600 -o "$(id -u)" -g "$(id -g)" /etc/rancher/k3s/k3s.yaml "$HOME/.kube/config"
export KUBECONFIG="$HOME/.kube/config"
# k3s's kubectl otherwise reads the root-only /etc/rancher/k3s/k3s.yaml
# ("permission denied"). Make every new shell use the private copy.
if ! grep -q 'KUBECONFIG=' "$HOME/.bashrc" 2>/dev/null; then
  # shellcheck disable=SC2016  # $HOME must stay literal in .bashrc
  echo 'export KUBECONFIG=$HOME/.kube/config' >> "$HOME/.bashrc"
fi

log "Waiting for the node to be Ready"
# Right after k3s starts the node isn't registered yet, and `kubectl wait`
# fails at once on "no matching resources". Wait for it to appear first.
for _ in $(seq 60); do
  [[ -n "$(kubectl get nodes -o name 2>/dev/null)" ]] && break
  sleep 5
done
kubectl wait --for=condition=Ready node --all --timeout=300s

log "Waiting for Traefik (k3s installs it a moment after the node starts)"
for _ in $(seq 60); do
  kubectl -n kube-system get deployment traefik >/dev/null 2>&1 && break
  sleep 5
done
kubectl -n kube-system rollout status deployment/traefik --timeout=300s

# ---------- 3. cert-manager ----------
log "Installing cert-manager $CERT_MANAGER_VERSION"
kubectl apply -f "https://github.com/cert-manager/cert-manager/releases/download/${CERT_MANAGER_VERSION}/cert-manager.yaml"
kubectl -n cert-manager wait --for=condition=Available deployment --all --timeout=300s

# ---------- 4. Let's Encrypt issuers ----------
log "Adding the Let's Encrypt issuers"
# The webhook can need a few more seconds after "Available"; retry briefly.
for attempt in $(seq 10); do
  if sed "s/__EMAIL__/${EMAIL}/" "$REPO_DIR/deploy/cluster/cluster-issuers.yaml" | kubectl apply -f -; then
    break
  fi
  [[ "$attempt" == 10 ]] && exit 1
  sleep 6
done

log "Done. Run \"source ~/.bashrc\" (or reconnect), then ./deploy/scripts/create-secrets.sh and ./deploy/scripts/deploy.sh"
kubectl get nodes -o wide
