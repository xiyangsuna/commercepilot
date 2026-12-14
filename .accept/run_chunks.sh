#!/bin/bash
cd ~/workspace/commercepilot/backend
PY=~/workspace/commercepilot/.venv/bin/python
OUT=/home/hatch/workspace/commercepilot/.accept/chunk-results.txt
: > $OUT
i=0
ls tests/test_*.py | split -n l/6 - /tmp/chunk_
for f in /tmp/chunk_*; do
  i=$((i+1))
  echo "=== chunk $i: $(cat $f | tr '\n' ' ')" >> $OUT
  $PY -m pytest $(cat $f) -q --basetemp=/home/hatch/workspace/commercepilot/.accept/pytest-chunk$i 2>&1 | tail -6 >> $OUT
done
echo "ALL CHUNKS DONE" >> $OUT
