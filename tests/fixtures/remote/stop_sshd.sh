#!/bin/bash
# Stops the test SSH server start_sshd.sh started, by the pid it wrote (never by name).
STATE="$HOME/cuse-sshd"
if [ -f "$STATE/sshd.pid" ]; then
  kill "$(cat "$STATE/sshd.pid")" && rm -f "$STATE/sshd.pid" && echo stopped
else
  echo "not running"
fi
