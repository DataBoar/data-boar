# Data Boar — Ansible Deployment

Two automation paths for deploying Data Boar on any Debian/Ubuntu host.
Pick the path that matches your infrastructure.

All plays set **`environment: "{{ labop_debian_unattended_apt_environment }}"`** (from **`group_vars/all.yml`**) so **`apt-listbugs`** does not abort unattended `apt` installs on Debian/Ubuntu. New playbooks must keep this pattern; CI enforces it — see **`tests/test_ansible_playbooks_unattended_apt.py`** and **[ops/automation/ansible/README.md](../../ops/automation/ansible/README.md)**.

---

## Prerequisites (both paths)

```bash
# Install Ansible (on your control machine, not the target)
sudo apt install ansible          # Debian/Ubuntu
# or: pip install ansible

# Install community.docker collection
ansible-galaxy collection install community.docker

# Clone the Data Boar repository
git clone https://github.com/DataBoar/data-boar.git
cd data-boar/deploy/ansible

# Create your inventory
cp inventory/hosts.ini.example inventory/hosts.ini
# Edit hosts.ini: add your server IP and SSH user

```

### Register the SSH host key

Ansible checks the SSH host key of every target. It refuses a host that is not in `known_hosts`. Register each target once, before the first run:

```bash
# On the target, through a trusted channel (provider console or physical access)
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub

# On the control machine: read the offered key and print its fingerprint
ssh-keyscan -t ed25519 <server> > /tmp/data_boar_host_key
ssh-keygen -lf /tmp/data_boar_host_key

# Only if both fingerprints are identical
cat /tmp/data_boar_host_key >> ~/.ssh/known_hosts
rm /tmp/data_boar_host_key

```

Use the same name or IP as in `inventory/hosts.ini`. If the fingerprints differ, stop and find out why. Do not turn the check off.

---

## Path A — Simple: pull image + Docker Compose (no Swarm)

Best for: single server, quick evaluation, existing Docker installs.

```bash
# Dry-run (show what would change, nothing applied)
ansible-playbook site.yml --check

# Apply
ansible-playbook site.yml

```

Data Boar listens on the server's `127.0.0.1:8088` only (host network, no API key). Reach it with `ssh -L 8088:127.0.0.1:8088 user@your-server` and open `http://127.0.0.1:8088`. **Not tested** with these settings.

---

## Path B — Full stack: Docker CE + Swarm + ctop + Data Boar service

Best for: fresh servers, reproducible lab environments, multi-node Swarm (extend the
inventory with additional hosts in the [data_boar] group).

```bash
# Dry-run
ansible-playbook site-full.yml --check

# Apply
ansible-playbook site-full.yml

```

This playbook:
1. Installs Docker CE (from the official Docker repository)
2. Initialises a single-node Docker Swarm (`docker swarm init`)
3. Installs `ctop` for real-time container monitoring
4. Pulls the Data Boar image and deploys it as a Swarm service

After apply:

```bash
# Monitor containers on the target
ssh user@your-server ctop

# Check Swarm service status
ssh user@your-server docker service ps data_boar

```

---

## Variables

Override any default in `group_vars/all.yml` or pass via `-e`:

| Variable | Default | Description |
|---|---|---|
| `data_boar_image` | `fabioleitao/data_boar:latest` | Docker image to pull |
| `data_boar_dir` | `/opt/data_boar` | Working directory on target |
| `swarm_enabled` | `false` | Set `true` for Path B / Swarm |
| `poc_db_bind_address` | `127.0.0.1` | Address that publishes the POC database port (`site-poc-db.yml`). Change it only on an isolated network, and set your own `poc_db_password` |

Example override:

```bash
ansible-playbook site.yml -e "data_boar_dir=/srv/data_boar"

```

---

## Verification

```bash
# Health check (from your control machine)
ssh user@<server> curl -s http://127.0.0.1:8088/health

# View logs on the target
ssh user@your-server docker logs -f data_boar

```

---

## Related documentation

- `deploy/docker-compose.yml` — base compose definition
- `docs/USAGE.md` — CLI and configuration reference
- `docs/TECH_GUIDE.md` — architecture overview
- `docs/deploy/DEPLOY.md` — Docker and manual deployment alternatives
