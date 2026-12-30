# NOT TESTED: this module has not been applied with OpenTofu (#2692).
# ---------------------------------------------------------------------------
# Data Boar — OpenTofu module (Docker provider, provider-agnostic)
#
# Usage:
#   tofu init
#   tofu plan
#   tofu apply
#
# After apply, pass the output host/port to Ansible for app configuration:
#   ansible-playbook -i inventory/ deploy/ansible/site.yml
# ---------------------------------------------------------------------------

# Pull the Data Boar image
resource "docker_image" "data_boar" {
  name         = var.data_boar_image
  keep_locally = false
}

# Run the Data Boar container
resource "docker_container" "data_boar" {
  name    = var.container_name
  image   = docker_image.data_boar.image_id
  restart = var.restart_policy

  # Host network: no published port; the app is reachable on this machine's 127.0.0.1 only (#2692).
  network_mode = "host"
  # The image sets API_HOST=0.0.0.0 (Dockerfile), which is refused without a key.
  env = ["API_HOST=127.0.0.1"]

  # Mount config file (must exist on host before apply)
  volumes {
    host_path = var.data_boar_config_path
    # The image reads /data/config.yaml (Dockerfile CMD / CONFIG_PATH).
    container_path = "/data/config.yaml"
    read_only      = true
  }

  # Mount report output directory
  volumes {
    host_path      = var.data_boar_output_dir
    container_path = "/app/reports"
    read_only      = false
  }

  healthcheck {
    # Distroless image has no curl; same check as the Dockerfile HEALTHCHECK (GET /health).
    test         = ["CMD", "/usr/local/bin/python3.14t", "-c", "import urllib.request, sys; r = urllib.request.urlopen('http://127.0.0.1:8088/health', timeout=8); sys.exit(0 if r.status == 200 else 1)"]
    interval     = "30s"
    timeout      = "10s"
    retries      = 3
    start_period = "15s"
  }

  labels {
    label = "app"
    value = "data-boar"
  }
}

# ---------------------------------------------------------------------------
# Optional: local PostgreSQL container for POC / testing
# Enable with: tofu apply -var="db_enabled=true" -var="db_password=secret"
# ---------------------------------------------------------------------------

resource "docker_image" "postgres" {
  count        = var.db_enabled ? 1 : 0
  name         = "postgres:16-alpine"
  keep_locally = false
}

resource "docker_container" "postgres" {
  count   = var.db_enabled ? 1 : 0
  name    = "data-boar-poc-db"
  image   = docker_image.postgres[0].image_id
  restart = "unless-stopped"

  lifecycle {
    precondition {
      condition     = trimspace(var.db_password) != ""
      error_message = "Set db_password to a non-empty value when db_enabled is true."
    }
  }

  # POC database: reachable from this machine only.
  ports {
    internal = 5432
    external = 5432
    ip       = "127.0.0.1"
  }

  env = [
    "POSTGRES_DB=poc_scan",
    "POSTGRES_USER=poc_user",
    "POSTGRES_PASSWORD=${var.db_password}",
  ]

  healthcheck {
    test     = ["CMD-SHELL", "pg_isready -U poc_user -d poc_scan"]
    interval = "10s"
    timeout  = "5s"
    retries  = 5
  }
}

# Generate a minimal Ansible inventory pointing at localhost
# (useful when running OpenTofu and Ansible on the same machine)
resource "local_file" "ansible_inventory" {
  content  = <<-INI
    [data_boar]
    localhost ansible_connection=local
  INI
  filename = "${path.module}/generated_inventory.ini"
}