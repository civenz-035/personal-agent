#!/usr/bin/env bash
# ------------------------------------------------------------
# File: test.sh
# ------------------------------------------------------------

echo "test m1 - m5"

for t in ./tests/test_m*;
do
    echo "Testing $t"
    python $t
done    


