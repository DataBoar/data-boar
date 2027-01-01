#!/usr/bin/env bats
# #2687: a bats failure must make check-all.sh exit non-zero.

load helpers

@test "a bats failure makes the check-all bats block exit with the bats status" {
  T=$(mktemp -d)
  printf '#!/usr/bin/env bash\nexit 7\n' > "$T/bats"
  chmod +x "$T/bats"
  sed -n '/^# #1926: optional bats slice/,/^fi$/p' "$REPO_ROOT/scripts/check-all.sh" > "$T/block.sh"
  PATH="$T:$PATH" REPO_ROOT="$T" run bash -euo pipefail "$T/block.sh"
  rm -rf "$T"
  [ "$status" -eq 7 ]
  [[ "$output" == *"ABORTED by bats"* ]]
}