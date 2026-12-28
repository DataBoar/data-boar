#!/usr/bin/env bats
# Tests for scripts/ansible-syntax-check.sh (#2670, task 5.53).

load helpers

# Mock ansible-galaxy that fails with network error (simulating galaxy.ansible.com 503)
setup() {
  # Create a temporary directory for our mock
  MOCK_DIR=$(mktemp -d)

  # Create mock ansible-galaxy that "fails" (simulates 503 from galaxy.ansible.com)
  cat > "$MOCK_DIR/ansible-galaxy" <<'EOF'
#!/usr/bin/env bash
# Mock that simulates galaxy.ansible.com returning 503
echo "ERROR! Unexpected exception, occurred while fetching the Ansible Galaxy content for the request" >&2
exit 1
EOF
  chmod +x "$MOCK_DIR/ansible-galaxy"

  # Prepend to PATH so mock is found first
  export PATH="$MOCK_DIR:$PATH"
}

teardown() {
  rm -rf "$MOCK_DIR"
}

# Test: when ansible-galaxy fails, script should still complete syntax checks
@test "ansible-syntax-check.sh continues when ansible-galaxy fails (galaxy.ansible.com 503 scenario)" {
  # Run the script - it should NOT exit non-zero just because ansible-galaxy failed
  run bash "$REPO_ROOT/scripts/ansible-syntax-check.sh"

  # Script must exit 0 even when ansible-galaxy fails
  [ "$status" -eq 0 ]

  # Should still output the success message
  [[ "$output" == *"ansible-syntax-check.sh: OK"* ]]

  # Should have attempted syntax checks (they print what they're checking)
  [[ "$output" == *"ansible-playbook --syntax-check"* ]]
}