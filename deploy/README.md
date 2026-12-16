# Deploy: k3s on one Oracle Cloud VM

```
Internet ─► Oracle Security List (22, 80, 443) ─► VM firewall (iptables)
        ─► Traefik (k3s ingress, HTTPS via cert-manager + Let's Encrypt)
        ─► frontend (nginx) ── /api/* ──► backend (FastAPI) ──► postgres (pgvector)
                                                         └──► storage (SeaweedFS S3)
           worker: CronJob, daily 08:00 IST ──────────────────► postgres / storage
```

| File | What it is |
|---|---|
| `k8s/kustomization.yaml` | Puts it all together (`kubectl apply -k deploy/k8s`), image tags, domain from `site.env` |
| `k8s/postgres.yaml`, `k8s/storage.yaml` | StatefulSets with their own disks (data survives restarts) |
| `k8s/backend.yaml` | API; an init container runs the migrations before it starts |
| `k8s/worker.yaml` | CronJob: `python -m app.worker --once` at 08:00 Asia/Kolkata |
| `k8s/frontend.yaml` | nginx serving the app, forwarding `/api` to the backend |
| `k8s/ingress.yaml` | Public entry: your domain, HTTPS certificate, http → https redirect |
| `k8s/network-policies.yaml` | Pod firewall: only frontend → backend → database paths are open |
| `k8s/config.yaml` | Settings that aren't secret |
| `k8s/site.env.example` | Your domain and Google client id (copy to `site.env`, not in Git) |
| `cluster/cluster-issuers.yaml` | Let's Encrypt issuers (applied once by `setup-vm.sh`) |
| `scripts/setup-vm.sh` | One-time VM setup: firewall, k3s, cert-manager |
| `scripts/create-secrets.sh` | Generates the passwords, asks for the API key, stores them in the cluster |
| `scripts/deploy.sh` | Applies the manifests and waits until everything is up |

Secrets never touch Git: they're generated on the VM and live only in the
`memoory-secrets` Secret.

## Before you start
- An Oracle VM (Ubuntu 24.04, aarch64) with a public IP, and ports **80** and **443** open in the subnet's Security List.
- A DuckDNS name (or any domain) pointing at that IP.
- The images on ghcr.io set to **Public** (GitHub → your profile → Packages → each `memoory-*` → Package settings → Change visibility).
- Your Google OAuth client: add `https://<your domain>` to **Authorized JavaScript origins**.

## Steps (on the VM)

```bash
# 1. Connect from your laptop
ssh -i ~/path/to/ssh-key.key ubuntu@<PUBLIC_IP>

# 2. Get the code
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/SundarChandran/Memoory.git
cd Memoory

# 3. Firewall, k3s, cert-manager, Let's Encrypt (about 3–5 minutes)
./deploy/scripts/setup-vm.sh you@example.com

# 4. Your settings
cp deploy/k8s/site.env.example deploy/k8s/site.env
nano deploy/k8s/site.env          # DOMAIN and GOOGLE_CLIENT_ID

# 5. Secrets (asks for the Anthropic API key, hidden)
./deploy/scripts/create-secrets.sh

# 6. Deploy (the first image pull takes a few minutes)
./deploy/scripts/deploy.sh
```

Then open `https://<your domain>`.

**Demo data (optional):** after signing in once with Google,
`kubectl -n memoory exec deploy/backend -- python -m app.seed you@gmail.com`

## Updating
```bash
cd ~/Memoory && git pull && ./deploy/scripts/deploy.sh
```
(The deploy workflow in the next PR will do this from GitHub.)

## Useful commands
```bash
kubectl -n memoory get pods                       # is everything Running?
kubectl -n memoory logs deploy/backend            # API logs
kubectl -n memoory logs deploy/backend -c migrate # migration logs
kubectl -n memoory describe certificate memoory-tls   # HTTPS certificate status
kubectl -n memoory create job --from=cronjob/worker worker-now   # run the worker now
kubectl -n memoory get jobs                       # worker runs
./deploy/scripts/create-secrets.sh --update-api-key   # rotate the Anthropic key
```

## If something is wrong
| Symptom | Check |
|---|---|
| Site doesn't load at all | `curl -I http://<PUBLIC_IP>` from your laptop. No answer: Security List ports 80/443, or rerun `setup-vm.sh` (VM firewall). |
| Pod `ImagePullBackOff` | The ghcr.io packages aren't Public yet. |
| Backend not Ready | `kubectl -n memoory logs deploy/backend`, and `.../health/ready` shows which of database/storage fails. |
| Browser says certificate not trusted | `kubectl -n memoory describe certificate memoory-tls`. The domain must point at the VM's IP, and port 80 must be reachable (Let's Encrypt checks over http). |
| Google sign-in fails | `https://<domain>` missing from the OAuth client's Authorized JavaScript origins, or a wrong `GOOGLE_CLIENT_ID` in `site.env` (then rerun `deploy.sh`). |
