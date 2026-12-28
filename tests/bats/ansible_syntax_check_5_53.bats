#!/usr/bin/env bats
# Tests for scripts/ansible-syntax-check.sh (#2670, task 5.53 fix2).
# Covers the Galaxy -> git fallback for ansible.posix when galaxy.ansible.com 503s.

load helpers

setup() {
  MOCK_DIR=$(mktemp -d)
  export PATH="$MOCK_DIR:$PATH"
}

teardown() {
  rm -rf "$MOCK_DIR"
}

# --- Scenario 1: Galaxy fails (503) -> git fallback succeeds -----------------

@test "galaxy 503 -> git fallback succeeds -> script exits 0 and baseline playbook syntax-check passes" {
  # Mock ansible-galaxy: fails with 503 when called with -r (Galaxy), succeeds
  # when called with git+ (fallback), and records which paths were taken.
  cat > "$MOCK_DIR/ansible-galaxy" <<'EOF'
#!/usr/bin/env bash
LOG="${MOCK_DIR:-/tmp}/ansible-galaxy-calls.log"
echo "ansible-galaxy $*" >> "$LOG"
for arg in "$@"; do
  if [[ "$arg" == git+* ]]; then
    echo "Installing collection from git fallback: $arg"
    exit 0
  fi
done
echo "ERROR! Unexpected exception, occurred while fetching the Ansible Galaxy content for the request" >&2
exit 1
EOF
  chmod +x "$MOCK_DIR/ansible-galaxy"
  export MOCK_DIR

  CALL_LOG="$MOCK_DIR/ansible-galaxy-calls.log"
  rm -f "$CALL_LOG"

  run bash "$REPO_ROOT/scripts/ansible-syntax-check.sh"

  # Script must exit 0
  [ "$status" -eq 0 ]

  # The Galaxy install must have been attempted first
  grep -q "collection install -r collections/requirements.yml" "$CALL_LOG"

  # The git fallback must have been attempted after the Galaxy failure
  grep -q "git+https://github.com/ansible-collections/ansible.posix.git" "$CALL_LOG"

  # The git fallback must be pinned to release 2.2.2 by commit
  grep -q "git+https://github.com/ansible-collections/ansible.posix.git,e98d9a0756458be1ac710988498000973889075c" "$CALL_LOG"

  # The syntax-check of the baseline playbook must actually pass (not just "script didn't crash")
  [[ "$output" == *"playbook: playbooks/lab-node-01-baseline.yml"* ]]

  # The script must print its OK marker
  [[ "$output" == *"ansible-syntax-check.sh: OK"* ]]
}

# --- Scenario 2: BOTH Galaxy and git fallback fail ---------------------------

@test "both galaxy and git fallback fail -> script warns and continues (both sources unavailable)" {
  # Mock ansible-galaxy that always fails (simulates both Galaxy AND GitHub being down)
  cat > "$MOCK_DIR/ansible-galaxy" <<'EOF'
#!/usr/bin/env bash
echo "ERROR! Unexpected exception, occurred while fetching the Ansible Galaxy content for the request" >&2
exit 1
EOF
  chmod +x "$MOCK_DIR/ansible-galaxy"

  run bash "$REPO_ROOT/scripts/ansible-syntax-check.sh"

  # The script must still exit 0 (warn-and-continue) - but this only works
  # because ansible.posix is already installed system-wide in the dev/CI env.
  # If it weren't, the baseline playbook syntax-check would fail here.
  [ "$status" -eq 0 ]

  # Both install attempts must have been made (Galaxy -r and git fallback)
  [[ "$output" == *"trying git fallback"* ]]

  # The "both failed" warning must be printed
  [[ "$output" == *"Both Galaxy and git fallback"* ]]

  # Syntax-check still runs (and passes here because the collection is cached
  # system-wide; in a truly offline env without the collection this would fail
  # for lab-node-01-baseline.yml, which is expected - the script does not
  # assert exit 0 for a playbook whose required collection is unavailable).
  [[ "$output" == *"ansible-playbook --syntax-check"* ]]
}
