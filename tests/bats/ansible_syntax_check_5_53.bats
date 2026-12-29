#!/usr/bin/env bats
# Tests for scripts/ansible-syntax-check.sh (#2670, task 5.53).
# Hermetic: the script runs from a temporary tree and both ansible binaries are
# mocked, so no host collection or ansible-core is needed.

load helpers

PIN="git+https://github.com/ansible-collections/ansible.posix.git,e98d9a0756458be1ac710988498000973889075c"

setup() {
  T=$(mktemp -d)
  mkdir -p "$T/bin" "$T/scripts" "$T/ops/automation/ansible/collections" \
    "$T/deploy/ansible/inventory"
  cp "$REPO_ROOT/scripts/ansible-syntax-check.sh" "$T/scripts/"
  cp "$REPO_ROOT/ops/automation/ansible/collections/requirements.yml" \
    "$T/ops/automation/ansible/collections/"
  export CALL_LOG="$T/galaxy-calls.log"
  export PATH="$T/bin:$PATH"

  # The baseline playbook needs ansible.posix on the first collections path,
  # like the real ansible-playbook does (exit 4 when it cannot be resolved).
  cat > "$T/bin/ansible-playbook" <<'EOF'
#!/usr/bin/env bash
pb="${!#}"
if [[ "$pb" == *lab-node-01-baseline.yml && ! -d "${ANSIBLE_COLLECTIONS_PATH%%:*}/ansible/posix" ]]; then
  echo "ERROR! couldn't resolve module/action 'ansible.posix.acl'" >&2
  exit 4
fi
echo "playbook: $pb"
EOF
  chmod +x "$T/bin/ansible-playbook"
}

teardown() {
  rm -rf "$T"
}

# $1 = "git-ok" (Galaxy 503, git fallback installs) or "all-fail"
mock_galaxy() {
  cat > "$T/bin/ansible-galaxy" <<EOF
#!/usr/bin/env bash
echo "ansible-galaxy \$*" >> "\$CALL_LOG"
dest=""
prev=""
for arg in "\$@"; do
  [[ "\$prev" == "-p" ]] && dest="\$arg"
  prev="\$arg"
done
if [[ "$1" == "git-ok" && "\$*" == *git+* ]]; then
  mkdir -p "\$dest/ansible/posix"
  exit 0
fi
echo "ERROR! failed to fetch Galaxy content (503)" >&2
exit 1
EOF
  chmod +x "$T/bin/ansible-galaxy"
}

@test "galaxy 503 -> pinned git fallback installs -> syntax-check passes" {
  mock_galaxy git-ok
  run bash "$T/scripts/ansible-syntax-check.sh"
  [ "$status" -eq 0 ]
  grep -q "collection install -r collections/requirements.yml" "$CALL_LOG"
  grep -qF "$PIN" "$CALL_LOG"
  [[ "$output" == *"playbook: playbooks/lab-node-01-baseline.yml"* ]]
  [[ "$output" != *"Both Galaxy and git fallback"* ]]
  [[ "$output" == *"ansible-syntax-check.sh: OK"* ]]
}

@test "galaxy and git fallback fail -> script warns and the syntax-check fails" {
  mock_galaxy all-fail
  run bash "$T/scripts/ansible-syntax-check.sh"
  [ "$status" -eq 4 ]
  [[ "$output" == *"trying git fallback"* ]]
  [[ "$output" == *"Both Galaxy and git fallback"* ]]
  [[ "$output" != *"ansible-syntax-check.sh: OK"* ]]
}
