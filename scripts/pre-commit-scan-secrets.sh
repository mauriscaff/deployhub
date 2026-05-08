#!/bin/sh
python -m app.cli scan-secrets --staged .
if [ "$?" -ne 0 ]; then
  echo "Secrets detected. Commit blocked." >&2
  exit 1
fi
