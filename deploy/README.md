# Deploy: k3s on one Oracle Cloud VM

```
Internet ─► Oracle Security List (22, 80, 443) ─► VM firewall (iptables)
        ─► Traefik (k3s ingress, HTTPS via cert-manager + Let's Encrypt)
        ─► frontend (nginx) ── /api/* ──► backend (FastAPI) ──► postgres (pgvector)
                                                         ├──► storage (SeaweedFS S3)
                                                         └──► ollama (fallback LLM, only if Claude fails)
           worker: CronJob, daily 08:00 IST ──────────────────► postgres / storage
           postgres-backup: CronJob, daily 02:30 IST ─────────► postgres → backups volume
```

| File | What it is |
|---|---|
| `k8s/kustomization.yaml` | Puts it all together (`kubectl apply -k deploy/k8s`), image tags, domain from `site.env` |
| `k8s/postgres.yaml`, `k8s/storage.yaml` | StatefulSets with their own disks (data survives restarts) |
| `k8s/backend.yaml` | API; an init container runs the migrations before it starts |
| `k8s/worker.yaml` | CronJob: `python -m app.worker --once` at 08:00 Asia/Kolkata |
| `k8s/backup.yaml`, `k8s/backup.sh` | CronJob: `pg_dump` at 02:30 IST to its own volume, keeps the last 7 |
| `k8s/ollama.yaml` | Fallback LLM (qwen2.5:3b on the CPU). Downloads the ~2 GB model on its first start; the deploy doesn't wait for it |
| `k8s/frontend.yaml` | nginx serving the app, forwarding `/api` to the backend |
| `k8s/ingress.yaml` | Public entry: your domain, HTTPS certificate, http → https redirect |
| `k8s/network-policies.yaml` | Pod firewall: only frontend → backend → database paths are open |
| `k8s/config.yaml` | Settings that aren't secret |
| `k8s/site.env.example` | Your domain and Google client id (copy to `site.env`, not in Git) |
| `cluster/cluster-issuers.yaml` | Let's Encrypt issuers (applied once by `setup-vm.sh`) |
| `scripts/setup-vm.sh` | One-time VM setup: firewall, k3s, cert-manager |
| `scripts/create-secrets.sh` | Generates the passwords, asks for the API key, stores them in the cluster |
| `scripts/deploy.sh` | Applies the manifests and waits until everything is up |
| `scripts/restore-db.sh` | Lists the backups, or restores one (with a safety copy first) |
| `scripts/setup-deploy-key.sh` | One-time: the restricted SSH key GitHub Actions deploys with |
| `scripts/remote-deploy.sh` | What that key runs: checks the commit is on main, checks it out, `deploy.sh` |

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

## Automatic deploys (GitHub Actions)

```
merge to main -> CI -> Publish images (:<sha>) -> Deploy workflow
  -> ssh with the deploy key -> remote-deploy.sh <sha> on the VM
  -> git checkout <sha> -> IMAGE_TAG=<sha> deploy.sh -> rolling update
  -> workflow checks https://<domain>/api/health/ready
```

The deploy key can only run `remote-deploy.sh` (a `command=` forced command
with `restrict` in `authorized_keys`): no shell, no terminal, no forwarding,
and it only deploys commits that are on `main`. The workflow pins the VM's
SSH host key, so it can't be tricked into talking to another server.

**One-time setup**

1. On the VM:
   ```bash
   cd ~/Memoory && git checkout main && git pull
   ./deploy/scripts/setup-deploy-key.sh <PUBLIC_IP>
   ```
   It prints two values and waits. Leave it open.
2. GitHub → repo **Settings → Environments → New environment** → name `production`.
   - *Deployment branches and tags*: **Selected branches** → add `main`.
   - **Environment secrets**:
     - `DEPLOY_SSH_KEY`: the whole private key the script printed, including the BEGIN/END lines.
     - `DEPLOY_KNOWN_HOSTS`: the one line it printed.
   - **Environment variables**:
     - `DEPLOY_HOST`: the VM's public IP.
     - `DEPLOY_URL`: `https://memoory.duckdns.org`.
3. Back on the VM, press Enter. The script deletes the private key from the VM.
4. Test: GitHub → **Actions → Deploy → Run workflow** (leave *sha* empty).

**Roll back:** Actions → Deploy → Run workflow → paste an older commit sha
from `main`. The images for every published commit stay on ghcr.io.

**By hand** (on the VM), if ever needed:
```bash
cd ~/Memoory && git checkout main && git pull && ./deploy/scripts/deploy.sh   # images "latest"
```

## Backups
Every night at 02:30 IST the `postgres-backup` CronJob writes
`memoory-<UTC date-time>.dump` (pg_dump, custom format) to the `backups`
volume and keeps the newest 7. Each dump is checked with `pg_restore --list`
before it counts.

```bash
kubectl -n memoory create job --from=cronjob/postgres-backup backup-now   # back up now
./deploy/scripts/restore-db.sh                                            # list backups
./deploy/scripts/restore-db.sh memoory-20261216-210000.dump               # restore one
```

The restore asks you to type `RESTORE`, stops the backend, saves the current
data as `pre-restore-<time>.dump`, restores, and starts the backend again.
Remove `pre-restore-*` dumps yourself when you no longer need them.

**Off the VM:** the backups sit on the VM's disk, so they cover mistakes, not a
lost VM. Copy one to your laptop now and then:
```bash
# on the VM
kubectl -n memoory cp postgres-0:/backups/memoory-20261216-210000.dump ~/memoory.dump
# on your laptop
scp -i ~/path/to/ssh-key.key ubuntu@<PUBLIC_IP>:~/memoory.dump .
```
Bill files (SeaweedFS) aren't in these dumps.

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
| `ollama-0` not Ready | First start: still downloading the model, see `kubectl -n memoory logs ollama-0`. Until it's Ready, a Claude outage shows "AI unavailable" as before. |
| Browser says certificate not trusted | `kubectl -n memoory describe certificate memoory-tls`. The domain must point at the VM's IP, and port 80 must be reachable (Let's Encrypt checks over http). |
| Google sign-in fails | `https://<domain>` missing from the OAuth client's Authorized JavaScript origins, or a wrong `GOOGLE_CLIENT_ID` in `site.env` (then rerun `deploy.sh`). |
